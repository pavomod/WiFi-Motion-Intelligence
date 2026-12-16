"""Analytics & history over stored data (always filtered by ``source``)."""
from __future__ import annotations

import csv
import io
import json
import math
import time
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Tuple

import numpy as np

from .domain import FloorPlan
from .storage import Storage

MOVE_TYPES = {"track_new", "zone_enter", "motion_start"}


def _hours(ts) -> np.ndarray:
    """Local hour of day for many unix timestamps (vectorised; uses current UTC offset)."""
    if len(ts) == 0:
        return np.zeros(0, dtype=int)
    off = time.localtime().tm_gmtoff
    return ((np.asarray(ts, dtype=float) + off) // 3600 % 24).astype(int)


def hourly_profile(st: Storage, source: str, since: float, until: float) -> List[Dict]:
    """Activity by hour of day: track-seconds (presence) and movement events."""
    ev = st.event_rows(source, since, until)
    days = max(1.0, (until - since) / 86400)
    off = int(time.localtime().tm_gmtoff)
    pres = np.zeros(24)
    # aggregated in the database: one row per hour of day instead of ~10^5 points
    for h, c in st.query("SELECT ((CAST(ts AS BIGINT) + ?) / 3600) % 24 AS h, COUNT(*) FROM track_points "
                         "WHERE source=? AND ts>=? AND ts<=? GROUP BY h", (off, source, since, until)):
        pres[int(h) % 24] += c
    eh = _hours([r[0] for r in ev])
    et = [r[1] for r in ev]
    moves = np.bincount(eh[[t in MOVE_TYPES for t in et]], minlength=24).astype(float) if ev else np.zeros(24)
    anomalies = np.bincount(eh[[t in ("anomaly", "transient") for t in et]], minlength=24).astype(float) if ev else np.zeros(24)
    # track points are stored at 1 Hz -> minutes of tracked presence per day
    return [{"hour": h, "presence_min": round(pres[h] / 60 / days, 2), "movements": round(moves[h] / days, 2),
             "anomalies": round(anomalies[h] / days, 2)} for h in range(24)]


def spatial(st: Storage, source: str, since: float, until: float, fp: FloorPlan, res: float = 0.5) -> Dict:
    nx, ny = int(math.ceil(fp.width / res)), int(math.ceil(fp.height / res))
    grid = np.zeros((ny, nx))
    zones: Counter = Counter()
    rows = st.query("SELECT CAST(x / ? AS INTEGER) AS j, CAST(y / ? AS INTEGER) AS i, zone, COUNT(*) FROM track_points "
                    "WHERE source=? AND ts>=? AND ts<=? AND x IS NOT NULL GROUP BY j, i, zone", (res, res, source, since, until))
    for j, i, z, c in rows:
        grid[min(max(int(i), 0), ny - 1), min(max(int(j), 0), nx - 1)] += c
        zones[z or "fuori"] += c
    tot = sum(zones.values()) or 1
    return {
        "nx": nx, "ny": ny, "res": res, "max": float(grid.max()),
        "data": np.round(grid / (grid.max() or 1), 4).ravel().tolist(),
        "zones": [{"zone": z, "name": fp.room_name(z), "share": round(c / tot, 4), "seconds": c} for z, c in zones.most_common()],
        "points": int(tot) if zones else 0,
    }


def frequency(st: Storage, source: str, since: float, until: float, buckets: int = 48) -> Dict:
    ev = st.event_rows(source, since, until)
    edges = np.linspace(since, until, buckets + 1)
    types = sorted({r[1] for r in ev})
    series = []
    idx = np.clip(np.searchsorted(edges, [r[0] for r in ev], side="right") - 1, 0, buckets - 1) if ev else []
    counts = defaultdict(lambda: np.zeros(buckets, dtype=int))
    for k, r in zip(idx, ev):
        counts[r[1]][k] += 1
    for b in range(buckets):
        row = {"t": float(edges[b]), **{t: int(counts[t][b]) for t in types}}
        series.append(row)
    return {"types": types, "series": series, "totals": dict(Counter(r[1] for r in ev)), "bucket_s": float((until - since) / buckets)}


def anomalies(st: Storage, source: str, since: float, until: float) -> Dict:
    """Anomaly analysis: rejected single-link activations, transients, node faults,
    plus statistical outliers of the per-minute motion intensity (robust z > 4)."""
    evs = st.events(source, since, until, types=["anomaly", "transient", "node", "system"], limit=1000)
    m = st.metrics(source, since, until)
    outliers = []
    if len(m) > 30:
        ts = np.array([r[0] for r in m])
        inten = np.array([r[2] or 0 for r in m])
        minute = (ts // 60).astype(int)
        uniq, inv = np.unique(minute, return_inverse=True)
        per_min = np.bincount(inv, weights=inten) / np.bincount(inv)
        med = np.median(per_min)
        mad = np.median(np.abs(per_min - med)) * 1.4826 + 1e-6
        z = (per_min - med) / mad
        for k in np.argsort(-z)[:20]:
            if z[k] > 4:
                outliers.append({"ts": float(uniq[k] * 60), "intensity": round(float(per_min[k]), 3), "z": round(float(z[k]), 1)})
    by_type = Counter(e["type"] for e in evs)
    return {"events": evs[:300], "by_type": dict(by_type), "intensity_outliers": sorted(outliers, key=lambda o: o["ts"])}


def summarize_period(st: Storage, source: str, since: float, until: float) -> Dict:
    m = st.query("SELECT COUNT(*), AVG(motion_intensity), AVG(quality) FROM metrics WHERE source=? AND ts>=? AND ts<=?", (source, since, until))[0]
    ev = st.query("SELECT type, COUNT(*) FROM events WHERE source=? AND ts>=? AND ts<=? GROUP BY type", (source, since, until))
    tp = st.query("SELECT COUNT(*), COUNT(DISTINCT track_id) FROM track_points WHERE source=? AND ts>=? AND ts<=?", (source, since, until))[0]
    zone = st.query("SELECT zone, COUNT(*) AS c FROM track_points WHERE source=? AND ts>=? AND ts<=? GROUP BY zone ORDER BY c DESC LIMIT 1",
                    (source, since, until))
    hours = max(1e-6, (until - since) / 3600)
    evc = dict(ev)
    moves = sum(v for k, v in evc.items() if k in MOVE_TYPES)
    # data coverage: metrics are written once per second (live) or minute (history)
    return {
        "since": since, "until": until,
        "has_data": bool(m[0]),
        "movement_events": moves,
        "movement_events_per_h": round(moves / hours, 2),
        "anomalies": evc.get("anomaly", 0) + evc.get("transient", 0),
        "distinct_tracks": int(tp[1] or 0),
        "presence_hours": round((tp[0] or 0) / 3600, 2),
        "mean_intensity": round(float(m[1] or 0), 3),
        "mean_quality": round(float(m[2] or 0), 1),
        "top_zone": zone[0][0] if zone else None,
    }


def compare(st: Storage, source: str, a: Tuple[float, float], b: Tuple[float, float]) -> Dict:
    pa, pb = summarize_period(st, source, *a), summarize_period(st, source, *b)
    delta = {}
    for k, v in pa.items():
        if not (pa["has_data"] and pb["has_data"]):
            break
        if isinstance(v, (int, float)) and not isinstance(v, bool) and k not in ("since", "until") and isinstance(pb.get(k), (int, float)):
            delta[k] = None if v == 0 else round((pb[k] - v) / abs(v) * 100, 1)
    return {"a": pa, "b": pb, "delta_pct": delta,
            "hourly_a": hourly_profile(st, source, *a), "hourly_b": hourly_profile(st, source, *b)}


def history(st: Storage, source: str, since: float, until: float, max_points: int = 600) -> Dict:
    m = st.metrics(source, since, until)
    if not m:
        return {"series": []}
    arr = np.array([[r[0], r[1] or 0, r[2] or 0, r[3] or 0, r[4] or 0] for r in m], dtype=float)
    edges = np.linspace(since, until, max_points + 1)
    idx = np.clip(np.searchsorted(edges, arr[:, 0], side="right") - 1, 0, max_points - 1)
    out = []
    for b in np.unique(idx):
        sel = arr[idx == b]
        out.append({"t": float(edges[b]), "entities": round(float(sel[:, 1].mean()), 2), "entities_max": int(sel[:, 1].max()),
                    "intensity": round(float(sel[:, 2].mean()), 3), "events_per_min": round(float(sel[:, 3].mean()), 2),
                    "quality": round(float(sel[:, 4].mean()), 1)})
    return {"series": out}


def export(st: Storage, source: str, since: float, until: float, kind: str, fmt: str) -> Tuple[bytes, str]:
    if kind == "events":
        rows = st.events(source, since, until, limit=1_000_000)
        cols = ["id", "ts", "type", "severity", "zone", "track_id", "confidence", "message", "source"]
        data = [[r[c] for c in cols] for r in reversed(rows)]
    elif kind == "tracks":
        cols = ["ts", "track_id", "x", "y", "zone", "speed", "confidence"]
        data = [list(r) for r in st.track_points(source, since, until)]
    elif kind == "metrics":
        cols = ["ts", "entity_count", "motion_intensity", "events_per_min", "quality", "active_links", "active_nodes"]
        data = [list(r) for r in st.metrics(source, since, until)]
    else:
        raise ValueError("kind deve essere events | tracks | metrics")
    if fmt == "json":
        payload = {"source": source, "simulated": source == "demo", "since": since, "until": until, "kind": kind,
                   "columns": cols, "rows": [dict(zip(cols, r)) for r in data]}
        return json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json"
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols if kind == "events" else cols + ["source"])
    for r in data:
        w.writerow(list(r) if kind == "events" else list(r) + [source])
    return buf.getvalue().encode("utf-8"), "text/csv"
