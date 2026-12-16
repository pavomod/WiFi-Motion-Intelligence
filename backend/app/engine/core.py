"""Motion Detection Engine orchestrator.

    DataSource.read() ─► LinkProcessor (per link: DSP + anomaly detection + features)
                     ─► SensorFusion (multi-link correlation, RTI image, detections)
                     ─► MultiTargetTracker (Kalman + Hungarian, persistent vs transient)
                     ─► classification ─► events ─► storage ─► WebSocket snapshot
"""
from __future__ import annotations

import logging
import math
import time
from collections import deque
from typing import Deque, Dict, List, Optional, Tuple

import numpy as np

from ..domain import Event, Node
from ..sources.base import DataSource
from ..storage import Storage
from .classification import MLClassifier, feature_vector, rule_activity
from .fusion import FusionResult, SensorFusion
from .link_processor import LinkProcessor
from .tracking import MultiTargetTracker

log = logging.getLogger("wmi.engine")

MOVEMENT_EVENT_TYPES = ("track_new", "zone_enter", "motion_start")


class SensingEngine:
    def __init__(self, source: DataSource, storage: Optional[Storage], classifier: Optional[MLClassifier] = None,
                 persist: bool = True, clock=None, auto_calibrate: Optional[bool] = None):
        self.clock = clock or time.time
        self.source = source
        self.tag = source.kind
        self.storage = storage
        self.persist = persist and storage is not None
        self.fp = source.floorplan()
        self.fp_rev = 0          # bumped when the floor plan is edited at runtime
        self.procs: Dict[str, LinkProcessor] = {}
        self.fusion = SensorFusion(self.fp, min_support=2)
        self.tracker = MultiTargetTracker(bounds=(self.fp.width, self.fp.height))
        self.classifier = classifier or MLClassifier()
        self.recent_events: Deque[Event] = deque(maxlen=300)
        self._new_events: List[Event] = []
        self._ev_times: Deque[Tuple[float, str]] = deque(maxlen=2000)
        self._rate_limit: Dict[str, float] = {}
        self._track_zone: Dict[str, Optional[str]] = {}
        self._motion_on = False
        self._motion_ticks = 0
        self._quiet_ticks = 0
        self._node_status: Dict[str, str] = {}
        self._last_persist = 0.0
        self._last_heat_acc = 0.0
        self.calib_until: Optional[float] = None
        self.calib_started: Optional[float] = None
        self.calib_duration = 0.0
        self.selected_link: Optional[str] = None
        self.last_fusion: Optional[FusionResult] = None
        self.loc_errors: Deque[float] = deque(maxlen=300)
        self.tick = 0
        self.last_error: Optional[str] = None
        self._auto_calibrated = not (auto_calibrate if auto_calibrate is not None else source.kind == 'demo')
        self.started_at = self.clock()

    # ------------------------------------------------------------- events
    def emit(self, type_: str, message: str, severity: str = "info", zone: Optional[str] = None,
             track_id: Optional[str] = None, confidence: Optional[float] = None, rate_key: Optional[str] = None,
             rate_s: float = 0.0, ts: Optional[float] = None) -> None:
        now = ts or self.clock()
        if rate_key:
            if now - self._rate_limit.get(rate_key, 0) < rate_s:
                return
            self._rate_limit[rate_key] = now
        ev = Event(type_, message, severity, zone, track_id, None if confidence is None else round(confidence, 3), self.tag, now)
        if self.persist:
            try:
                ev.id = self.storage.insert_event(ev)
            except Exception as e:  # storage problems must never stop sensing
                self.last_error = f"storage: {e}"
        self.recent_events.appendleft(ev)
        self._new_events.append(ev)
        self._ev_times.append((now, type_))

    # -------------------------------------------------------- calibration
    def start_calibration(self, duration_s: float = 8.0) -> None:
        now = self.clock()
        self.calib_started = now
        self.calib_until = now + duration_s
        self.calib_duration = duration_s
        for p in self.procs.values():
            p.begin_calibration()
        self.source.set_empty_room(True)
        self.tracker.reset()
        self.emit("calibration", f"Calibrazione avviata ({duration_s:.0f} s): mantenere l'ambiente vuoto e immobile")

    def _finish_calibration(self) -> None:
        ok = sum(1 for p in self.procs.values() if p.end_calibration())
        self.calib_until = None
        self.source.set_empty_room(False)
        sev = "info" if ok == len(self.procs) and ok > 0 else "warning"
        self.emit("calibration", f"Calibrazione completata: baseline acquisita su {ok}/{len(self.procs)} link", sev)

    def calibration_status(self) -> Dict[str, object]:
        now = self.clock()
        active = self.calib_until is not None
        prog = 0.0
        if active and self.calib_duration > 0:
            prog = float(np.clip((now - self.calib_started) / self.calib_duration, 0, 1))
        return {
            "active": active,
            "progress": round(prog, 3),
            "calibrated_links": sum(1 for p in self.procs.values() if p.calibrated),
            "total_links": len(self.procs),
        }

    # --------------------------------------------------------------- step
    def step(self) -> Dict[str, object]:
        now = self.clock()
        self.tick += 1
        self._new_events = []
        try:
            frames = self.source.read()
        except Exception as e:
            frames = []
            self.last_error = f"acquisizione: {e}"
            self.emit("system", f"Errore di acquisizione: {e}", "alert", rate_key="acq_err", rate_s=10)

        for fr in frames:
            p = self.procs.get(fr.link_id)
            if p is None:
                p = self.procs[fr.link_id] = LinkProcessor(fr.link_id, fr.tx, fr.rx)
            try:
                p.push(fr)
            except Exception as e:
                self.last_error = f"link {fr.link_id}: {e}"

        calibrating = self.calib_until is not None
        states = {lid: p.process(now, calibrating) for lid, p in self.procs.items()}

        # automatic first calibration in demo (the simulator starts with an empty room)
        if not self._auto_calibrated and self.procs and now - self.started_at > 2.0 and not calibrating:
            self._auto_calibrated = True
            self.start_calibration(6.0)
            calibrating = True
        if calibrating and now >= (self.calib_until or 0):
            self._finish_calibration()
            calibrating = False

        nodes = {n.id: n for n in self.source.nodes() if n.registered}
        self._check_nodes(nodes)
        self.fusion.update_geometry(nodes, list(self.procs.keys()))
        all_cal = bool(self.procs) and all(p.calibrated for p in self.procs.values())
        fr = self.fusion.fuse(states, all_cal) if not calibrating else FusionResult(None, [], [], [], False, 0.0, {}, self.fusion.can_localize())
        self.last_fusion = fr

        # tracking (only when the geometry allows localisation)
        dets = fr.detections if fr.localization else []
        new_c, del_c, del_t = self.tracker.step(now, dets)
        self._merge_duplicates()
        for tr in self.tracker.tracks:
            tr.zone = self.fp.zone_of(float(tr.x[0]), float(tr.x[1]))
            tr.activity = rule_activity(tr.speed, tr.mean_z, tr.doppler_speed)
            tr.category, tr.category_p = self.classifier.predict(feature_vector(tr))
        for tr in new_c:
            self._track_zone[tr.id] = tr.zone
            self.emit("track_new", f"Nuova traccia {tr.id} in {self.fp.room_name(tr.zone)}", "alert" if self._night(now) else "info",
                      tr.zone, tr.id, tr.confidence())
        for tr in self.tracker.confirmed():
            prev = self._track_zone.get(tr.id)
            if tr.zone != prev and tr.zone is not None and tr.id in self._track_zone:
                self.emit("zone_enter", f"{tr.id}: {self.fp.room_name(prev)} → {self.fp.room_name(tr.zone)}", "info", tr.zone, tr.id, tr.confidence())
            self._track_zone[tr.id] = tr.zone
        for tr in del_c:
            dwell = now - tr.born
            self._track_zone.pop(tr.id, None)
            self.emit("track_lost", f"Traccia {tr.id} terminata (permanenza {dwell:.0f} s, ultima zona {self.fp.room_name(tr.zone)})",
                      "info", tr.zone, tr.id)
        for tr in del_t:
            if tr.hits >= 2:
                self.emit("transient", f"Variazione occasionale non confermata in {self.fp.room_name(self.fp.zone_of(float(tr.x[0]), float(tr.x[1])))}",
                          "info", self.fp.zone_of(float(tr.x[0]), float(tr.x[1])), None, rate_key="transient", rate_s=8)
        for lid in fr.transients:
            self.emit("anomaly", f"Attivazione isolata sul link {lid} scartata (nessuna correlazione multi-nodo: probabile interferenza)",
                      "warning", rate_key=f"tr_{lid}", rate_s=20)

        # global motion state with hysteresis
        motion_now = (len(self.tracker.confirmed()) > 0) if fr.localization else (len(fr.active_links) > 0)
        if motion_now:
            self._motion_ticks += 1
            self._quiet_ticks = 0
        else:
            self._quiet_ticks += 1
            self._motion_ticks = 0
        if not self._motion_on and self._motion_ticks >= (3 if fr.localization else 8):
            self._motion_on = True
            where = ", ".join(fr.active_links[:3]) if not fr.localization else "ambiente"
            self.emit("motion_start", f"Inizio attività rilevata ({where})", "info")
        elif self._motion_on and self._quiet_ticks >= 15:
            self._motion_on = False
            self.emit("motion_end", "Fine attività: nessun movimento rilevato", "info")
        if not motion_now and not calibrating and self._quiet_ticks > 25:
            for p in self.procs.values():
                p.adapt_baseline()

        # demo-only validation against simulator ground truth + ML labels
        gt = self.source.ground_truth()
        if gt is not None and fr.localization:
            for tr in self.tracker.confirmed():
                best = min(gt, key=lambda g: math.hypot(g.x - tr.x[0], g.y - tr.x[1]), default=None)
                if best is None:
                    continue
                d = math.hypot(best.x - tr.x[0], best.y - tr.x[1])
                self.loc_errors.append(d)
                if d < 1.2 and self.tick % 2 == 0:
                    self.classifier.add_sample(feature_vector(tr), best.category)

        if self.persist and now - self._last_persist >= 1.0:
            self._last_persist = now
            self._persist(now, fr, nodes)
        return self.snapshot(now, fr, nodes, states, gt)

    def _merge_duplicates(self) -> None:
        conf = self.tracker.confirmed()
        drop = set()
        for i in range(len(conf)):
            for j in range(i + 1, len(conf)):
                a, b = conf[i], conf[j]
                if a.id in drop or b.id in drop:
                    continue
                if math.hypot(a.x[0] - b.x[0], a.x[1] - b.x[1]) < 0.45:
                    drop.add(b.id if a.born <= b.born else a.id)
        if drop:
            self.tracker.tracks = [t for t in self.tracker.tracks if t.id not in drop]

    @staticmethod
    def _night(now: float) -> bool:
        h = time.localtime(now).tm_hour
        return h >= 23 or h < 6

    def _check_nodes(self, nodes: Dict[str, Node]) -> None:
        for nid, n in nodes.items():
            prev = self._node_status.get(nid)
            if prev is not None and prev != n.status:
                if n.status == "offline":
                    self.emit("node", f"Nodo {nid} offline: copertura ridotta, fusione ricalcolata", "warning", rate_key=f"n_{nid}", rate_s=5)
                elif n.status == "online" and prev == "offline":
                    self.emit("node", f"Nodo {nid} di nuovo online", "info")
            self._node_status[nid] = n.status

    def _persist(self, now: float, fr: FusionResult, nodes: Dict[str, Node]) -> None:
        try:
            k = self.kpis(now, fr, nodes)
            self.storage.insert_metrics([(now, self.tag, k["entity_count"] if k["entity_count"] is not None else (1 if self._motion_on else 0),
                                          k["motion_intensity"], k["events_per_min"], k["quality"], k["active_links"], k["active_nodes"])])
            rows = [(now, self.tag, t.id, float(t.x[0]), float(t.x[1]), t.zone, t.speed, t.confidence()) for t in self.tracker.confirmed()]
            self.storage.insert_track_points(rows)
        except Exception as e:
            self.last_error = f"storage: {e}"

    # ------------------------------------------------------------- outputs
    def quality(self, nodes: Dict[str, Node]) -> Tuple[float, Dict[str, float]]:
        states = [p.state for p in self.procs.values()]
        if not nodes or not states:
            return 0.0, {}
        avail = sum(1 for n in nodes.values() if n.status == "online") / len(nodes)
        links_ok = sum(1 for s in states if not s.stale) / len(states)
        snrs = [s.snr_db for s in states if s.snr_db is not None and not s.stale]
        has_csi = any(s.has_csi for s in states)
        snr = float(np.clip((np.median(snrs) - 5) / 20, 0, 1)) if snrs else 0.4
        nominal = 50.0 if has_csi else 10.0
        rates = [s.pkt_rate for s in states if not s.stale]
        rate = float(np.clip(np.median(rates) / nominal, 0, 1)) if rates else 0.0
        calib = sum(1 for p in self.procs.values() if p.calibrated) / len(self.procs)
        hw = 1.0 if has_csi else 0.45
        geo = 1.0 if self.fusion.can_localize() else 0.3
        parts = {"nodi": avail, "link": links_ok, "snr": snr, "campionamento": rate, "calibrazione": calib, "hardware": hw, "geometria": geo}
        w = {"nodi": 0.15, "link": 0.15, "snr": 0.15, "campionamento": 0.15, "calibrazione": 0.15, "hardware": 0.1, "geometria": 0.15}
        q = 100 * sum(parts[k] * w[k] for k in w)
        return round(q, 1), {k: round(v, 3) for k, v in parts.items()}

    def kpis(self, now: float, fr: FusionResult, nodes: Dict[str, Node]) -> Dict[str, object]:
        conf = self.tracker.confirmed()
        q, parts = self.quality(nodes)
        while self._ev_times and self._ev_times[0][0] < now - 3600:
            self._ev_times.popleft()
        epm = sum(1 for t, ty in self._ev_times if t >= now - 60 and ty in MOVEMENT_EVENT_TYPES)
        if fr.localization:
            n = len(conf)
            tent = sum(1 for t in self.tracker.tracks if not t.confirmed and t.hits >= 2)
            merged = sum(1 for t in conf if t.sigma > 0.9)
            low_c = sum(1 for t in conf if t.confidence() < 0.3)
            count, rng = n, [max(0, n - low_c), n + tent + merged]
        else:
            count, rng = None, [1 if self._motion_on else 0, None]
        last = self.recent_events[0].to_dict() if self.recent_events else None
        return {
            "active_nodes": sum(1 for n in nodes.values() if n.status == "online"),
            "total_nodes": len(nodes),
            "active_aps": sum(1 for n in nodes.values() if n.status == "online" and n.role in ("tx", "txrx")),
            "active_links": len([s for s in self.procs.values() if not s.state.stale]),
            "total_links": len(self.procs),
            "entity_count": count,
            "entity_range": rng,
            "events_per_min": epm,
            "motion_intensity": round(fr.motion_intensity, 3),
            "motion_active": self._motion_on,
            "quality": q,
            "quality_parts": parts,
            "last_event": last,
        }

    def system_status(self, nodes: Dict[str, Node], q: float) -> Dict[str, str]:
        if self.calib_until is not None:
            return {"state": "calibrazione", "message": "Acquisizione baseline ambiente vuoto"}
        if not self.procs:
            return {"state": "nessun dato", "message": "In attesa di pacchetti dai nodi" + (f" — {self.last_error}" if self.last_error else "")}
        if all(p.state.stale for p in self.procs.values()):
            return {"state": "nessun dato", "message": "Nessun pacchetto recente dai nodi"}
        offline = [n.id for n in nodes.values() if n.status != "online"]
        if offline or q < 55:
            return {"state": "degradato", "message": ("Nodi offline: " + ", ".join(offline)) if offline else "Qualità di rilevamento ridotta"}
        return {"state": "operativo", "message": "Acquisizione ed elaborazione regolari"}

    def snapshot(self, now: float, fr: FusionResult, nodes: Dict[str, Node], states, gt) -> Dict[str, object]:
        k = self.kpis(now, fr, nodes)
        tracks = []
        for t in self.tracker.tracks:
            if not t.confirmed:
                continue
            a, b, ang = t.ellipse()
            hist = list(t.history)[-150::3]
            tracks.append({
                "id": t.id, "x": round(float(t.x[0]), 2), "y": round(float(t.x[1]), 2),
                "vx": round(float(t.x[2]), 2), "vy": round(float(t.x[3]), 2),
                "speed": round(t.speed, 2), "heading": None if t.heading_deg is None else round(t.heading_deg, 1),
                "dwell_s": round(now - t.born, 1),
                "state": "attiva" if t.misses <= 5 else "mantenuta", "confidence": round(t.confidence(), 3),
                "ellipse": [round(a, 2), round(b, 2), round(ang, 1)], "zone": t.zone, "zone_name": self.fp.room_name(t.zone),
                "activity": t.activity, "category": t.category,
                "category_p": None if t.category_p is None else round(t.category_p, 2),
                "support": t.support, "doppler_speed": round(t.doppler_speed, 2),
                "history": [[h[1], h[2]] for h in hist],
            })
        heat = None
        if fr.image is not None:
            img = fr.image
            scale = max(3.0, float(img.max()))
            heat = {"nx": self.fusion.nx, "ny": self.fusion.ny, "res": self.fusion.res,
                    "max": round(float(img.max()), 3), "data": np.clip(img / scale * 255, 0, 255).astype(np.uint8).ravel().tolist()}
        heat_acc = None
        if now - self._last_heat_acc > 3.0:
            self._last_heat_acc = now
            acc = self.fusion.heat_acc
            if acc.max() > 0:
                heat_acc = {"nx": self.fusion.nx, "ny": self.fusion.ny, "res": self.fusion.res,
                            "data": np.clip(acc / acc.max() * 255, 0, 255).astype(np.uint8).ravel().tolist()}
        sel = self.selected_link if self.selected_link in self.procs else (sorted(self.procs)[0] if self.procs else None)
        q = k["quality"]
        snap = {
            "type": "snapshot",
            "ts": now,
            "source": self.tag,
            "config": self.source.config,
            "status": self.system_status(nodes, q),
            "capabilities": self.source.capabilities(),
            "kpi": k,
            "nodes": [n.to_dict() for n in self.source.nodes()],
            "links": [s.to_dict() for s in states.values()],
            "tracks": tracks,
            "detections": [{"x": round(d.x, 2), "y": round(d.y, 2), "sigma": round(float(math.sqrt(max(np.linalg.eigvalsh(d.cov)))), 2),
                            "support": d.support, "confidence": round(d.confidence, 3)} for d in fr.detections],
            "heatmap": heat,
            "heat_acc": heat_acc,
            "zones": {zid: round(v, 3) for zid, v in fr.zone_activity.items()},
            "localization": fr.localization,
            "calibration": self.calibration_status(),
            "selected_link": sel,
            "floorplan_rev": self.fp_rev,
            "chart": self.procs[sel].chart_snapshot() if sel else {},
            "events_new": [e.to_dict() for e in self._new_events],
            "error": self.last_error,
        }
        if gt is not None:
            snap["ground_truth"] = [g.__dict__ for g in gt]
            snap["loc_error_m"] = round(float(np.mean(self.loc_errors)), 2) if self.loc_errors else None
        return snap
