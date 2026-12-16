"""System manager: owns the active data source + engine, the real-time loop
and the WebSocket fan-out. Switching mode tears down and rebuilds the pipeline
so demo, live and analysis never share state."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import OrderedDict
from typing import Dict, Optional, Set

from fastapi import WebSocket

from .backfill import backfill
from .config import settings
from .engine.classification import MLClassifier
from .engine.core import SensingEngine
from .sources.base import DataSource
from .sources.live import LiveSource
from .sources.simulator import Simulator
from .storage import Storage

log = logging.getLogger("wmi.manager")
VERSION = "1.0.0"


class SystemManager:
    def __init__(self) -> None:
        self.storage = Storage(settings.database_url)
        self.classifier = MLClassifier()
        self.mode = settings.start_mode if settings.start_mode in ("demo", "live", "analysis") else "demo"
        self.config = settings.start_config if settings.start_config in ("A", "B") else "B"
        self.source: Optional[DataSource] = None
        self.engine: Optional[SensingEngine] = None
        self.clients: Set[WebSocket] = set()
        self.last_snapshot: Optional[Dict] = None
        self.analysis_results: "OrderedDict[str, Dict]" = OrderedDict()
        self._task: Optional[asyncio.Task] = None
        self._lock = asyncio.Lock()
        self.started = time.time()
        self.loop_ms = 0.0

    # ----------------------------------------------------------- lifecycle
    async def startup(self) -> None:
        await asyncio.to_thread(self._backfill_demo)
        await self.set_mode(self.mode, self.config)

    def _backfill_demo(self) -> None:
        try:
            from .sources.simulator import demo_floorplan

            backfill(self.storage, demo_floorplan(), settings.demo_history_days)
        except Exception as e:
            log.error("Backfill fallito: %s", e)

    async def shutdown(self) -> None:
        await self._stop_pipeline()

    def _build_source(self, mode: str, config: str) -> Optional[DataSource]:
        if mode == "demo":
            return Simulator(config=config, seed=settings.random_seed)
        if mode == "live":
            return LiveSource(config=config, udp_host=settings.udp_host, udp_port=settings.udp_port,
                              host_scan=settings.host_rssi_scan, scan_interval=settings.host_rssi_interval_s)
        return None

    async def _stop_pipeline(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
        if self.source:
            await asyncio.to_thread(self.source.stop)
        self.source, self.engine = None, None

    async def set_mode(self, mode: str, config: str) -> None:
        async with self._lock:
            await self._stop_pipeline()
            self.mode, self.config = mode, config
            self.source = self._build_source(mode, config)
            if self.source is not None:
                await asyncio.to_thread(self.source.start)
                self.engine = SensingEngine(self.source, self.storage, self.classifier)
                self.engine.emit("system", f"Avvio modalità {mode.upper()} — configurazione {config}")
                self._task = asyncio.create_task(self._run())
            self.last_snapshot = self.idle_snapshot() if self.source is None else None
            await self.broadcast(self.last_snapshot or {"type": "mode", "mode": mode, "config": config})

    def idle_snapshot(self) -> Dict:
        return {"type": "snapshot", "ts": time.time(), "source": "analysis", "config": self.config,
                "status": {"state": "analisi offline", "message": "Acquisizione real-time sospesa: caricare un dataset nella sezione Analisi"},
                "kpi": None, "nodes": [], "links": [], "tracks": [], "detections": [], "events_new": []}

    async def _run(self) -> None:
        tick = settings.tick_s
        while True:
            t0 = time.perf_counter()
            try:
                snap = await asyncio.to_thread(self.engine.step)
                snap["mode"] = self.mode
                snap["loop_ms"] = round(self.loop_ms, 1)
                self.last_snapshot = snap
                await self.broadcast(snap)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # keep the loop alive; surface the error
                log.exception("Errore nel ciclo di elaborazione")
                await self.broadcast({"type": "error", "message": str(e), "ts": time.time()})
            self.loop_ms = (time.perf_counter() - t0) * 1000
            await asyncio.sleep(max(0.01, tick - (time.perf_counter() - t0)))

    # ------------------------------------------------------------ websocket
    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)
        await ws.send_text(json.dumps({"type": "hello", "version": VERSION, "mode": self.mode, "config": self.config}))
        if self.last_snapshot:
            await ws.send_text(json.dumps(self.last_snapshot, default=float))

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    async def broadcast(self, msg: Dict) -> None:
        if not self.clients:
            return
        text = json.dumps(msg, default=float)
        dead = []
        for ws in list(self.clients):
            try:
                await asyncio.wait_for(ws.send_text(text), timeout=1.0)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    async def handle_client_message(self, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            return
        if msg.get("action") == "select_link" and self.engine:
            self.engine.selected_link = msg.get("link_id")

    # --------------------------------------------------------------- misc
    def store_analysis(self, res: Dict) -> None:
        self.analysis_results[res["id"]] = res
        while len(self.analysis_results) > 8:
            self.analysis_results.popitem(last=False)
