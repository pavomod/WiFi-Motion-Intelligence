"""ANALYSIS MODE: offline processing of recorded CSI / RSSI datasets.

The recorded packets are replayed, in virtual time, through exactly the same
``SensingEngine`` used live (DSP -> detection -> fusion -> tracking), so the
results are comparable with real-time operation.

Accepted formats
----------------
CSV (header required)::

    timestamp,link_id,rssi[,amp][,phase][,csi]
    1712345678.020,AP-01->ESP-01,-48,"1.02;0.98;...","0.1;-0.2;...",

  ``link_id`` may be replaced by ``tx,rx`` columns. ``amp``/``phase`` are
  ';'-separated per-subcarrier values; ``csi`` is a raw "i r i r ..." buffer.
  Without amp/phase/csi the file is treated as RSSI-only.

esp-csi console logs: lines beginning with ``CSI_DATA`` (one receiver).

JSON::

    {"nodes": [{"id": "AP-01", "x": 1.5, "y": 0.3, "role": "tx"}, ...],
     "floorplan": {...optional...},
     "frames": [{"t": 1712345678.02, "link_id": "AP-01->ESP-01", "rssi": -48,
                 "amp": [...], "phase": [...]}]}
"""
from __future__ import annotations

import csv
import io
import json
import math
import time
import uuid
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

import numpy as np

from .domain import FloorPlan, LinkFrames, Node, Room
from .engine.core import SensingEngine
from .sources.base import DataSource
from .sources.csi_parse import parse_csi_line, raw_to_complex, select_data_subcarriers
from .sources.simulator import Simulator, demo_floorplan, demo_nodes


class DatasetError(ValueError):
    pass


# ------------------------------------------------------------------ parsing
def _vec(s: str) -> Optional[np.ndarray]:
    s = (s or "").strip()
    if not s:
        return None
    return np.array([float(v) for v in s.replace(",", ";").split(";") if v.strip()])


def parse_dataset(content: bytes, filename: str) -> Tuple[Dict[str, List[Tuple[float, float, Optional[np.ndarray]]]], Optional[List[Node]], Optional[FloorPlan]]:
    text = content.decode("utf-8", errors="ignore")
    packets: Dict[str, List[Tuple[float, float, Optional[np.ndarray]]]] = defaultdict(list)
    nodes, fp = None, None
    stripped = text.lstrip()
    if filename.lower().endswith(".json") or stripped.startswith("{"):
        try:
            d = json.loads(text)
        except json.JSONDecodeError as e:
            raise DatasetError(f"JSON non valido: {e}")
        if "frames" not in d:
            raise DatasetError("Il JSON deve contenere la chiave 'frames'")
        if d.get("nodes"):
            nodes = [Node(id=n["id"], name=n.get("name", n["id"]), kind=n.get("kind", "esp32"), role=n.get("role", "txrx"),
                          x=float(n.get("x", 0)), y=float(n.get("y", 0)), z=float(n.get("z", 1)), status="online",
                          registered=True, source="analysis") for n in d["nodes"]]
        if d.get("floorplan"):
            f = d["floorplan"]
            fp = FloorPlan.from_dict({"name": "Dataset", **f})
        for i, fr in enumerate(d["frames"]):
            try:
                lid = fr.get("link_id") or f"{fr['tx']}->{fr['rx']}"
                csi = None
                if fr.get("csi") is not None:
                    csi = raw_to_complex(fr["csi"])
                elif fr.get("amp") is not None:
                    amp = np.asarray(fr["amp"], dtype=float)
                    ph = np.asarray(fr.get("phase") or np.zeros_like(amp), dtype=float)
                    csi = select_data_subcarriers(amp * np.exp(1j * ph))
                packets[lid].append((float(fr["t"]), float(fr.get("rssi", np.nan)), csi))
            except Exception as e:
                raise DatasetError(f"Frame {i} non valido: {e}")
    elif "CSI_DATA" in text[:5000]:
        t0 = time.time()
        k = 0
        for line in text.splitlines():
            p = parse_csi_line(line)
            if p is None:
                continue
            # esp-csi logs often lack absolute timestamps: assume 100 Hz nominal spacing
            packets[f"{p['tx']}->RX"].append((t0 + k * 0.01, p["rssi"], p["csi"]))
            k += 1
    else:
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise DatasetError("CSV senza intestazione")
        cols = {c.strip().lower(): c for c in reader.fieldnames}
        tcol = cols.get("timestamp") or cols.get("t") or cols.get("time")
        if not tcol or "rssi" not in cols:
            raise DatasetError("Colonne richieste: timestamp, rssi e link_id (oppure tx, rx)")
        for i, row in enumerate(reader):
            try:
                lid = row.get(cols["link_id"]) if "link_id" in cols else f"{row[cols['tx']]}->{row[cols['rx']]}"
                csi = None
                if "csi" in cols and row.get(cols["csi"]):
                    csi = raw_to_complex([int(float(v)) for v in row[cols["csi"]].replace(";", " ").split()])
                elif "amp" in cols and row.get(cols["amp"]):
                    amp = _vec(row[cols["amp"]])
                    ph = _vec(row.get(cols.get("phase", ""), "")) if "phase" in cols else None
                    csi = select_data_subcarriers(amp * np.exp(1j * (ph if ph is not None and ph.size == amp.size else 0)))
                packets[lid].append((float(row[tcol]), float(row[cols["rssi"]]), csi))
            except Exception as e:
                raise DatasetError(f"Riga {i + 2} non valida: {e}")
    if not packets:
        raise DatasetError("Nessun pacchetto riconosciuto nel file")
    return packets, nodes, fp


# ------------------------------------------------------------------- replay
class ReplaySource(DataSource):
    kind = "analysis"

    def __init__(self, packets, nodes: List[Node], fp: FloorPlan, config: str):
        self.config = config
        self._fp = fp
        self._nodes = nodes
        self.clock_t = 0.0
        self.streams = {}
        for lid, pk in packets.items():
            pk.sort(key=lambda p: p[0])
            t = np.array([p[0] for p in pk])
            r = np.array([p[1] for p in pk], dtype=float)
            r = np.where(np.isfinite(r), r, np.nanmean(r) if np.isfinite(r).any() else -60.0)
            csis = [p[2] for p in pk]
            csi = np.vstack(csis) if all(c is not None for c in csis) and len({c.size for c in csis}) == 1 else None
            tx, rx = lid.split("->", 1) if "->" in lid else ("TX", lid)
            self.streams[lid] = (tx, rx, t, r, csi)
        self.t_start = min(s[2][0] for s in self.streams.values())
        self.t_end = max(s[2][-1] for s in self.streams.values())
        self._cursor = self.t_start

    def start(self) -> None: ...
    def stop(self) -> None: ...
    def floorplan(self) -> FloorPlan: return self._fp
    def nodes(self) -> List[Node]: return self._nodes

    def capabilities(self):
        csi = any(s[4] is not None for s in self.streams.values())
        return {"csi": csi, "rssi": True, "localization": True, "limitations": []}

    def read(self) -> List[LinkFrames]:
        a, b = self._cursor, self.clock_t
        self._cursor = b
        out = []
        for lid, (tx, rx, t, r, csi) in self.streams.items():
            i0, i1 = np.searchsorted(t, a, "right"), np.searchsorted(t, b, "right")
            if i1 > i0:
                out.append(LinkFrames(lid, tx, rx, t[i0:i1], r[i0:i1], None if csi is None else csi[i0:i1]))
        return out


def _auto_layout(link_ids: List[str]) -> List[Node]:
    """No coordinates given: place nodes on a circle (localisation then meaningless; flagged)."""
    ids = sorted({p for l in link_ids for p in l.split("->")})
    n = max(1, len(ids))
    return [Node(i, i, "esp32", "txrx", 5 + 4 * math.cos(2 * math.pi * k / n), 4 + 3 * math.sin(2 * math.pi * k / n), 1.0,
                 status="online", registered=True, source="analysis") for k, i in enumerate(ids)]


def _down(arr: List, n: int) -> List:
    if len(arr) <= n:
        return arr
    step = len(arr) / n
    return [arr[int(i * step)] for i in range(n)]


def run_analysis(content: bytes, filename: str, calibrate_first_s: float = 0.0, tick_s: float = 0.2) -> Dict[str, object]:
    t_begin = time.time()
    packets, nodes, fp = parse_dataset(content, filename)
    link_ids = list(packets.keys())
    geometry = "dataset"
    if nodes is None:
        demo_ids = {n.id for n in demo_nodes("B")} | {n.id for n in demo_nodes("A")}
        ids = {p for l in link_ids for p in l.split("->")}
        if ids <= demo_ids:
            nodes = [n for n in demo_nodes("B") + demo_nodes("A") if n.id in ids]
            uniq = {}
            for n in nodes:
                uniq.setdefault(n.id, n)
            nodes = list(uniq.values())
            for n in nodes:
                n.source = "analysis"
            geometry = "demo"
            fp = fp or demo_floorplan()
        else:
            nodes = _auto_layout(link_ids)
            geometry = "automatica (coordinate assenti: localizzazione non attendibile)"
    fp = fp or FloorPlan("Dataset", 10.0, 8.0, [Room("area", "Area", 0, 0, 10, 8)])
    has_csi = any(all(p[2] is not None for p in pk) for pk in packets.values())
    src = ReplaySource(packets, nodes, fp, "B" if has_csi else "A")
    clock = lambda: src.clock_t  # noqa: E731
    eng = SensingEngine(src, None, persist=False, clock=clock, auto_calibrate=False)
    src.clock_t = src.t_start
    if calibrate_first_s > 0:
        eng.start_calibration(calibrate_first_s)

    timeline, link_tl, tracks_seen = [], defaultdict(list), {}
    n_ticks = int(math.ceil((src.t_end - src.t_start) / tick_s)) + 1
    if n_ticks > 200000:
        raise DatasetError("Dataset troppo lungo per l'analisi interattiva (> 11 ore)")
    for _ in range(n_ticks):
        src.clock_t += tick_s
        snap = eng.step()
        k = snap["kpi"]
        timeline.append({"t": round(src.clock_t - src.t_start, 2), "intensity": k["motion_intensity"],
                         "entities": k["entity_count"], "active_links": len([l for l in snap["links"] if l["active"]]),
                         "quality": k["quality"], "motion": k["motion_active"]})
        for l in snap["links"]:
            link_tl[l["link_id"]].append(round(l["z"], 2))
        for tr in snap["tracks"]:
            s = tracks_seen.setdefault(tr["id"], {"id": tr["id"], "first": src.clock_t, "path": [], "zones": set(), "conf": []})
            s["last"] = src.clock_t
            s["path"].append((tr["x"], tr["y"]))
            s["zones"].add(tr["zone_name"])
            s["conf"].append(tr["confidence"])

    events = [e.to_dict() for e in reversed(eng.recent_events)]
    for e in events:
        e["t_rel"] = round(e["ts"] - src.t_start, 2)
    motion_frac = float(np.mean([p["motion"] for p in timeline])) if timeline else 0.0
    tracks = []
    for s in tracks_seen.values():
        p = np.array(s["path"])
        length = float(np.sum(np.hypot(*np.diff(p, axis=0).T))) if len(p) > 1 else 0.0
        tracks.append({"id": s["id"], "start_s": round(s["first"] - src.t_start, 1), "duration_s": round(s["last"] - s["first"], 1),
                       "path_m": round(length, 1), "zones": sorted(s["zones"]), "mean_conf": round(float(np.mean(s["conf"])), 2),
                       "path": _down([[round(x, 2), round(y, 2)] for x, y in s["path"]], 200)})
    n_pk = sum(len(v) for v in packets.values())
    dur = src.t_end - src.t_start
    acc = eng.fusion.heat_acc
    return {
        "id": uuid.uuid4().hex[:12],
        "filename": filename,
        "created": time.time(),
        "processing_s": round(time.time() - t_begin, 2),
        "summary": {
            "duration_s": round(dur, 1), "packets": n_pk, "links": len(packets), "csi": has_csi,
            "mean_rate_hz": round(n_pk / max(dur, 1e-6) / max(1, len(packets)), 1),
            "motion_fraction": round(motion_frac, 3), "tracks": len(tracks),
            "events": len(events), "anomalies": sum(1 for e in events if e["type"] in ("anomaly", "transient")),
            "geometry": geometry, "calibration": f"primi {calibrate_first_s:.0f} s" if calibrate_first_s > 0 else "baseline adattiva (nessuna calibrazione)",
            "localization": eng.fusion.can_localize(),
        },
        "timeline": _down(timeline, 1500),
        "links": {lid: _down(v, 600) for lid, v in link_tl.items()},
        "events": events[:2000],
        "tracks": tracks,
        "nodes": [n.to_dict() for n in nodes],
        "floorplan": fp.to_dict(),
        "heatmap": {"nx": eng.fusion.nx, "ny": eng.fusion.ny, "res": eng.fusion.res,
                    "data": (np.clip(acc / acc.max() * 255, 0, 255).astype(np.uint8).ravel().tolist() if acc.max() > 0 else [])},
    }


def generate_sample(seconds: float = 45.0, fs: float = 20.0, fmt: str = "json", seed: int = 11) -> Tuple[bytes, str]:
    """Record a synthetic dataset from the simulator (clearly labelled as simulated)."""
    clk = {"t": 1_700_000_000.0}
    sim = Simulator("B", seed=seed, fs=fs, max_people=2, clock=lambda: clk["t"])
    sim._empty_room_until = clk["t"] + 8.0
    sim.start()
    frames = []
    for _ in range(int(seconds / 0.2)):
        clk["t"] += 0.2
        for fr in sim.read():
            amp = np.abs(fr.csi)
            ph = np.angle(fr.csi)
            for i in range(len(fr.t)):
                frames.append((float(fr.t[i]), fr.link_id, float(fr.rssi[i]), amp[i], ph[i]))
    frames.sort(key=lambda f: f[0])
    if fmt == "csv":
        buf = io.StringIO()
        buf.write("timestamp,link_id,rssi,amp,phase\n")
        for t, lid, r, a, p in frames:
            buf.write(f"{t:.3f},{lid},{r:.0f},{';'.join(f'{v:.4f}' for v in a)},{';'.join(f'{v:.3f}' for v in p)}\n")
        return buf.getvalue().encode(), "text/csv"
    doc = {
        "description": "DATASET SIMULATO generato da Wi-Fi Motion Intelligence (demo). I primi 8 s sono a stanza vuota.",
        "simulated": True,
        "nodes": [{"id": n.id, "x": n.x, "y": n.y, "z": n.z, "role": n.role, "kind": n.kind} for n in sim.nodes()],
        "floorplan": sim.floorplan().to_dict(),
        "frames": [{"t": round(t, 3), "link_id": lid, "rssi": r, "amp": np.round(a, 4).tolist(), "phase": np.round(p, 3).tolist()}
                   for t, lid, r, a, p in frames],
    }
    return json.dumps(doc, separators=(",", ":")).encode(), "application/json"
