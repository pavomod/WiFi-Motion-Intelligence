"""Wi-Fi Motion Intelligence — FastAPI application.

Interactive API documentation: http://localhost:8000/docs (Swagger) and /redoc.
Real-time stream: ws://localhost:8000/ws/live
"""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict, List, Literal, Optional

import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import analytics
from .analysis import DatasetError, generate_sample, run_analysis
from .config import BASE_DIR, settings
from .domain import FloorPlan, Node, Room
from .manager import VERSION, SystemManager
from .sources.live import LiveSource

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("wmi")
mgr = SystemManager()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await mgr.startup()
    yield
    await mgr.shutdown()


TAGS = [
    {"name": "system", "description": "Stato del sistema e modalità operative (DEMO / LIVE / ANALYSIS, configurazione A/B)"},
    {"name": "realtime", "description": "Ultimo snapshot, tracce correnti, link. Lo stream continuo è su WebSocket `/ws/live`"},
    {"name": "nodes", "description": "Rete di sensing multi-nodo: discovery, registrazione, coordinate, test, sincronizzazione"},
    {"name": "calibration", "description": "Acquisizione baseline a stanza vuota"},
    {"name": "analytics", "description": "Storico, profili orari, distribuzione spaziale, anomalie, confronto periodi, export"},
    {"name": "analysis", "description": "Analisi offline di dataset CSI/RSSI registrati"},
    {"name": "ml", "description": "Classificatore ML opzionale (scikit-learn)"},
]

app = FastAPI(
    title="Wi-Fi Motion Intelligence API",
    version=VERSION,
    description=(
        "Backend di Wi-Fi Sensing: acquisizione CSI/RSSI, elaborazione del segnale, rilevamento del movimento, "
        "sensor fusion multi-nodo, tracking temporaneo anonimo.\n\n"
        "Ogni dato è marcato con `source` = `demo` (simulato) | `live` (hardware reale) | `analysis` (dataset offline). "
        "Le stime di posizione sono probabilistiche e accompagnate da incertezza e confidenza."
    ),
    openapi_tags=TAGS,
    lifespan=lifespan,
)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins.split(","), allow_methods=["*"], allow_headers=["*"])


# ------------------------------------------------------------------ schemas
class ModeRequest(BaseModel):
    mode: Literal["demo", "live", "analysis"]
    config: Literal["A", "B"] = "B"


class NodeIn(BaseModel):
    id: str = Field(..., min_length=1, max_length=40, description="ID univoco del dispositivo")
    name: Optional[str] = None
    kind: Literal["router", "ap", "esp32", "sensor", "receiver", "host"] = "esp32"
    role: Literal["tx", "rx", "txrx"] = "rx"
    x: float = Field(0.0, ge=-1, le=200)
    y: float = Field(0.0, ge=-1, le=200)
    z: float = Field(1.0, ge=0, le=20)
    ip: Optional[str] = None
    mac: Optional[str] = None


class NodeUpdate(BaseModel):
    name: Optional[str] = None
    role: Optional[Literal["tx", "rx", "txrx"]] = None
    x: Optional[float] = Field(None, ge=-1, le=200)
    y: Optional[float] = Field(None, ge=-1, le=200)
    z: Optional[float] = Field(None, ge=0, le=20)
    ip: Optional[str] = None


class CalibrationRequest(BaseModel):
    duration_s: float = Field(8.0, ge=3, le=120)


class RoomIn(BaseModel):
    id: str
    name: str
    x: float
    y: float
    w: float = Field(..., gt=0)
    h: float = Field(..., gt=0)


class FloorPlanIn(BaseModel):
    name: str
    width: float = Field(..., gt=0, le=200)
    height: float = Field(..., gt=0, le=200)
    rooms: List[RoomIn] = []
    walls: List[List[float]] = Field([], description="Segmenti di parete [x1,y1,x2,y2]; se vuoto derivati dai contorni delle stanze")
    doors: List[List[float]] = Field([], description="Aperture [x,y,larghezza] sulle pareti")


# ------------------------------------------------------------------ helpers
def _engine():
    if mgr.engine is None or mgr.source is None:
        raise HTTPException(409, "Nessuna acquisizione attiva (modalità ANALYSIS): passare a DEMO o LIVE")
    return mgr.engine


def _period(since: Optional[float], until: Optional[float], hours: float) -> tuple:
    until = until or time.time()
    since = since or until - hours * 3600
    if since >= until:
        raise HTTPException(422, "Intervallo temporale non valido")
    return since, until


def _src(source: Optional[str]) -> str:
    s = source or ("live" if mgr.mode == "live" else "demo")
    if s not in ("demo", "live", "analysis"):
        raise HTTPException(422, "source deve essere demo | live | analysis")
    return s


def _floorplan_for(source: str) -> FloorPlan:
    if mgr.source is not None and mgr.source.kind == source:
        return mgr.source.floorplan()
    if source == "live":
        from .sources.live import load_floorplan

        return load_floorplan()
    from .sources.simulator import demo_floorplan

    return demo_floorplan()


# ------------------------------------------------------------------- system
@app.get("/api/health", tags=["system"])
def health():
    return {"status": "ok", "version": VERSION, "time": time.time()}


@app.get("/api/system", tags=["system"], summary="Stato del sistema")
def system():
    src = mgr.source
    return {
        "version": VERSION,
        "mode": mgr.mode,
        "config": mgr.config,
        "source": src.kind if src else "analysis",
        "simulated": mgr.mode == "demo",
        "capabilities": src.capabilities() if src else None,
        "storage": mgr.storage.backend,
        "uptime_s": round(time.time() - mgr.started, 1),
        "tick_s": settings.tick_s,
        "loop_ms": round(mgr.loop_ms, 1),
        "clients": len(mgr.clients),
        "udp_port": settings.udp_port,
        "status": (mgr.last_snapshot or {}).get("status"),
    }


@app.post("/api/system/mode", tags=["system"], summary="Cambia modalità operativa / configurazione")
async def set_mode(req: ModeRequest):
    await mgr.set_mode(req.mode, req.config)
    return system()


@app.get("/api/floorplan", tags=["system"], summary="Planimetria (della sorgente attiva o di quella indicata)")
def get_floorplan(source: Optional[str] = None):
    if source:
        return _floorplan_for(_src(source)).to_dict()
    if mgr.source:
        return mgr.source.floorplan().to_dict()
    return _floorplan_for("demo").to_dict()


@app.put("/api/floorplan", tags=["system"], summary="Imposta la planimetria (solo LIVE)")
def put_floorplan(fp: FloorPlanIn):
    if not isinstance(mgr.source, LiveSource):
        raise HTTPException(409, "La planimetria è modificabile solo in modalità LIVE (la demo usa un ambiente fisso)")
    plan = FloorPlan.from_dict(fp.model_dump())
    mgr.source.set_floorplan(plan)
    mgr.engine.fp = plan
    mgr.engine.fp_rev += 1
    mgr.engine.tracker.bounds = (plan.width, plan.height)
    from .engine.fusion import SensorFusion

    mgr.engine.fusion = SensorFusion(plan)
    return plan.to_dict()


# ----------------------------------------------------------------- realtime
@app.get("/api/snapshot", tags=["realtime"], summary="Ultimo snapshot completo (stesso formato del WebSocket)")
def snapshot():
    if not mgr.last_snapshot:
        raise HTTPException(503, "Nessuno snapshot ancora disponibile")
    return JSONResponse(mgr.last_snapshot)


@app.get("/api/tracks", tags=["realtime"], summary="Tracce confermate correnti")
def tracks():
    return (mgr.last_snapshot or {}).get("tracks", [])


@app.get("/api/tracks/{track_id}", tags=["realtime"])
def track(track_id: str):
    eng = _engine()
    for t in eng.tracker.tracks:
        if t.id == track_id:
            a, b, ang = t.ellipse()
            return {"id": t.id, "x": float(t.x[0]), "y": float(t.x[1]), "speed": t.speed, "heading": t.heading_deg,
                    "dwell_s": time.time() - t.born, "confidence": t.confidence(), "ellipse": [a, b, ang],
                    "zone": t.zone, "activity": t.activity, "category": t.category, "confirmed": t.confirmed,
                    "history": [list(h) for h in t.history]}
    raise HTTPException(404, "Traccia non trovata (gli ID sono temporanei)")


@app.get("/api/links", tags=["realtime"])
def links():
    eng = _engine()
    return [p.state.to_dict() for p in eng.procs.values()]


@app.get("/api/events", tags=["analytics"], summary="Eventi registrati")
def events(source: Optional[str] = None, since: Optional[float] = None, until: Optional[float] = None,
           type: Optional[str] = Query(None, description="tipi separati da virgola"), limit: int = Query(200, le=5000)):
    s, u = _period(since, until, 24)
    return mgr.storage.events(_src(source), s, u, types=type.split(",") if type else None, limit=limit)


# -------------------------------------------------------------------- mapping
@app.get("/api/mapping/estimate", tags=["analytics"],
         summary="Stima della planimetria (pareti, porte, ambienti) dalle traiettorie e dall'attenuazione dei link")
def mapping_estimate(source: Optional[str] = None, hours: float = Query(24.0, gt=0, le=24 * 30)):
    from .engine.mapping import StaticLink, TrackPoint, compare_to_plan, estimate_floorplan

    src = _src(source)
    if src == "analysis":
        raise HTTPException(422, "La stima della planimetria usa lo storico DEMO o LIVE")
    until = time.time()
    rows = mgr.storage.track_points(src, until - hours * 3600, until, limit=2_000_000)
    # only estimator output: the simulated history used for the analytics demo (T-H*) is excluded
    pts = [TrackPoint(r[0], r[1], r[2], r[3], r[6] or 0.5) for r in rows if not str(r[1]).startswith("T-H")]
    fp = _floorplan_for(src)
    links = []
    if mgr.engine is not None and mgr.source is not None and mgr.source.kind == src:
        nodes = {n.id: n for n in mgr.source.nodes()}
        for lid, p in mgr.engine.procs.items():
            a, b = lid.split("->", 1)
            rssi = getattr(p, "baseline_rssi", None)
            if rssi is not None and a in nodes and b in nodes:
                links.append(StaticLink((nodes[a].x, nodes[a].y), (nodes[b].x, nodes[b].y), float(rssi)))
    res = estimate_floorplan(pts, fp.width, fp.height, links)
    res["source"] = src
    res["simulated"] = src == "demo"
    if src == "demo" and res.get("status") == "ok":
        res["validation"] = compare_to_plan(res, fp.walls, fp.width, fp.height)
    return res


# -------------------------------------------------------------------- nodes
@app.get("/api/nodes", tags=["nodes"])
def nodes():
    if mgr.source is None:
        return []
    return [n.to_dict() for n in mgr.source.nodes()]


@app.post("/api/nodes/discover", tags=["nodes"], summary="Ricerca dispositivi disponibili non ancora registrati")
async def discover():
    _engine()
    found = await asyncio.to_thread(mgr.source.discover)
    return [n.to_dict() for n in found]


@app.post("/api/nodes", tags=["nodes"], summary="Registra un nodo (nuovo o scoperto)")
def register(node: NodeIn):
    eng = _engine()
    n = Node(node.id, node.name or "", node.kind, node.role, node.x, node.y, node.z, node.ip or "", node.mac or "",
             source=eng.tag)
    try:
        res = mgr.source.register_node(n)
    except NotImplementedError as e:
        raise HTTPException(400, str(e))
    eng.emit("node", f"Nodo {res.id} registrato in ({res.x:.1f}, {res.y:.1f}, {res.z:.1f}) m")
    return res.to_dict()


@app.put("/api/nodes/{node_id}", tags=["nodes"], summary="Aggiorna coordinate / ruolo di un nodo")
def update_node(node_id: str, upd: NodeUpdate):
    _engine()
    try:
        n = mgr.source.update_node(node_id, **upd.model_dump())
    except KeyError:
        raise HTTPException(404, "Nodo non trovato")
    # geometry changed: baselines of affected links are no longer valid
    for lid, p in mgr.engine.procs.items():
        if node_id in lid.split("->") and (upd.x is not None or upd.y is not None):
            p.calibrated = False
    return n.to_dict()


@app.delete("/api/nodes/{node_id}", tags=["nodes"])
def delete_node(node_id: str):
    _engine()
    try:
        mgr.source.remove_node(node_id)
    except KeyError:
        raise HTTPException(404, "Nodo non trovato")
    for lid in [l for l in mgr.engine.procs if node_id in l.split("->")]:
        del mgr.engine.procs[lid]
    return {"deleted": node_id}


@app.post("/api/nodes/{node_id}/test", tags=["nodes"], summary="Test della qualità del segnale di un nodo")
def test_node(node_id: str):
    eng = _engine()
    node = next((n for n in mgr.source.nodes() if n.id == node_id), None)
    if node is None:
        raise HTTPException(404, "Nodo non trovato")
    ls = [p.state for lid, p in eng.procs.items() if node_id in lid.split("->")]
    if not ls:
        return {"node": node_id, "verdict": "nessun dato", "links": [], "advice": "Il nodo non partecipa ad alcun link attivo: verificare registrazione, ruolo e alimentazione."}
    nominal = getattr(mgr.source, "nominal_rate_hz", None) or (50.0 if any(s.has_csi for s in ls) else 10.0)
    rows = []
    for s in ls:
        loss = float(np.clip(1 - s.pkt_rate / nominal, 0, 1)) if s.pkt_rate else 1.0
        rows.append({"link": s.link_id, "pkt_rate": round(s.pkt_rate, 1), "loss_pct": round(loss * 100, 1),
                     "rssi_mean": None if s.rssi_mean is None else round(s.rssi_mean, 1), "rssi_std": round(s.rssi_std, 2),
                     "snr_db": None if s.snr_db is None else round(s.snr_db, 1), "stale": s.stale, "calibrated": s.calibrated})
    snr = [r["snr_db"] for r in rows if r["snr_db"] is not None]
    rssi = [r["rssi_mean"] for r in rows if r["rssi_mean"] is not None]
    loss = float(np.mean([r["loss_pct"] for r in rows]))
    issues = []
    if loss > 20:
        issues.append(f"perdita pacchetti elevata ({loss:.0f}%)")
    if rssi and np.mean(rssi) < -78:
        issues.append("RSSI debole: avvicinare il nodo o ridurre ostacoli")
    if snr and np.median(snr) < 12:
        issues.append("SNR basso: possibili interferenze")
    if any(r["stale"] for r in rows):
        issues.append("alcuni link non ricevono pacchetti")
    verdict = "ottimo" if not issues else ("sufficiente" if len(issues) == 1 else "insufficiente")
    return {"node": node_id, "verdict": verdict, "issues": issues, "links": rows,
            "advice": "Nessuna azione necessaria." if not issues else "; ".join(issues)}


@app.post("/api/nodes/sync", tags=["nodes"], summary="Sincronizzazione temporale dei nodi")
def sync_nodes():
    eng = _engine()
    res = mgr.source.time_sync()
    eng.emit("node", f"Sincronizzazione temporale eseguita su {len(res)} nodi")
    return {"offsets_before_ms": res, "nodes": [n.to_dict() for n in mgr.source.nodes()],
            "note": "In LIVE l'offset è stimato dai timestamp dei pacchetti; i nodi con firmware compatibile si riallineano al comando broadcast."}


# -------------------------------------------------------------- calibration
@app.post("/api/calibration/start", tags=["calibration"], summary="Avvia la calibrazione (ambiente vuoto)")
def calib_start(req: CalibrationRequest):
    eng = _engine()
    if eng.calib_until is not None:
        raise HTTPException(409, "Calibrazione già in corso")
    eng.start_calibration(req.duration_s)
    return eng.calibration_status()


@app.get("/api/calibration", tags=["calibration"])
def calib_status():
    return _engine().calibration_status()


# ---------------------------------------------------------------- analytics
@app.get("/api/analytics/history", tags=["analytics"], summary="Serie storica di entità, intensità, eventi/min, qualità")
def a_history(source: Optional[str] = None, since: Optional[float] = None, until: Optional[float] = None, hours: float = 24,
              points: int = Query(300, ge=10, le=2000)):
    s, u = _period(since, until, hours)
    return analytics.history(mgr.storage, _src(source), s, u, points)


@app.get("/api/analytics/hourly", tags=["analytics"], summary="Attività per fascia oraria (media giornaliera)")
def a_hourly(source: Optional[str] = None, since: Optional[float] = None, until: Optional[float] = None, hours: float = 168):
    s, u = _period(since, until, hours)
    return analytics.hourly_profile(mgr.storage, _src(source), s, u)


@app.get("/api/analytics/spatial", tags=["analytics"], summary="Distribuzione spaziale delle rilevazioni")
def a_spatial(source: Optional[str] = None, since: Optional[float] = None, until: Optional[float] = None, hours: float = 168,
              res: float = Query(0.5, ge=0.2, le=2)):
    s, u = _period(since, until, hours)
    src = _src(source)
    return analytics.spatial(mgr.storage, src, s, u, _floorplan_for(src), res)


@app.get("/api/analytics/frequency", tags=["analytics"], summary="Frequenza degli eventi per tipo")
def a_frequency(source: Optional[str] = None, since: Optional[float] = None, until: Optional[float] = None, hours: float = 24,
                buckets: int = Query(48, ge=4, le=500)):
    s, u = _period(since, until, hours)
    return analytics.frequency(mgr.storage, _src(source), s, u, buckets)


@app.get("/api/analytics/anomalies", tags=["analytics"], summary="Analisi delle anomalie")
def a_anomalies(source: Optional[str] = None, since: Optional[float] = None, until: Optional[float] = None, hours: float = 168):
    s, u = _period(since, until, hours)
    return analytics.anomalies(mgr.storage, _src(source), s, u)


@app.get("/api/analytics/compare", tags=["analytics"], summary="Confronto tra due periodi")
def a_compare(a_since: float, a_until: float, b_since: float, b_until: float, source: Optional[str] = None):
    if a_since >= a_until or b_since >= b_until:
        raise HTTPException(422, "Periodi non validi")
    return analytics.compare(mgr.storage, _src(source), (a_since, a_until), (b_since, b_until))


@app.get("/api/export", tags=["analytics"], summary="Esportazione dati in CSV o JSON")
def export(kind: Literal["events", "tracks", "metrics"] = "events", format: Literal["csv", "json"] = "csv",
           source: Optional[str] = None, since: Optional[float] = None, until: Optional[float] = None, hours: float = 24):
    s, u = _period(since, until, hours)
    src = _src(source)
    data, mime = analytics.export(mgr.storage, src, s, u, kind, format)
    fname = f"wmi_{src}_{kind}_{time.strftime('%Y%m%d_%H%M', time.localtime(u))}.{format}"
    return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{fname}"'})


# ----------------------------------------------------------------------- ML
@app.get("/api/ml/classifier", tags=["ml"])
def ml_info():
    return mgr.classifier.info()


@app.post("/api/ml/classifier/train", tags=["ml"], summary="Addestra il classificatore persona/oggetto sui campioni raccolti")
async def ml_train():
    try:
        return await asyncio.to_thread(mgr.classifier.train)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/ml/classifier/reset", tags=["ml"])
def ml_reset():
    mgr.classifier.model = None
    mgr.classifier.samples.clear()
    mgr.classifier.report = {}
    return mgr.classifier.info()


# ----------------------------------------------------------------- analysis
@app.post("/api/analysis/upload", tags=["analysis"], summary="Carica e analizza un dataset CSI/RSSI (CSV, JSON, log esp-csi)")
async def analysis_upload(file: UploadFile = File(...), calibrate_first_s: float = Form(0.0)):
    content = await file.read()
    if len(content) > 200 * 1024 * 1024:
        raise HTTPException(413, "File troppo grande (max 200 MB)")
    try:
        res = await asyncio.to_thread(run_analysis, content, file.filename or "dataset", calibrate_first_s)
    except DatasetError as e:
        raise HTTPException(422, str(e))
    except Exception as e:
        log.exception("analisi fallita")
        raise HTTPException(500, f"Errore durante l'analisi: {e}")
    mgr.store_analysis(res)
    return res


@app.get("/api/analysis", tags=["analysis"], summary="Elenco analisi recenti")
def analysis_list():
    return [{"id": r["id"], "filename": r["filename"], "created": r["created"], "summary": r["summary"]}
            for r in reversed(mgr.analysis_results.values())]


@app.get("/api/analysis/sample", tags=["analysis"], summary="Scarica un dataset di esempio (SIMULATO)")
async def analysis_sample(format: Literal["json", "csv"] = "json", seconds: float = Query(45, ge=10, le=180)):
    data, mime = await asyncio.to_thread(generate_sample, seconds, 20.0, format)
    return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="wmi_sample_simulato.{format}"'})


@app.get("/api/analysis/{aid}", tags=["analysis"])
def analysis_get(aid: str):
    r = mgr.analysis_results.get(aid)
    if r is None:
        raise HTTPException(404, "Analisi non trovata")
    return r


# --------------------------------------------------------------- websocket
@app.websocket("/ws/live")
async def ws_live(ws: WebSocket):
    await mgr.connect(ws)
    try:
        while True:
            msg = await ws.receive_text()
            await mgr.handle_client_message(msg)
    except WebSocketDisconnect:
        pass
    finally:
        mgr.disconnect(ws)


# ------------------------------------------------- built frontend (optional)
DIST = BASE_DIR.parent / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = (DIST / path).resolve()
        if path and f.is_file() and DIST.resolve() in f.parents:
            return FileResponse(f)
        # index.html must be revalidated so a rebuilt frontend is picked up (assets are content-hashed)
        return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache"})
