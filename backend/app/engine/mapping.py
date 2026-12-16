"""Floor-plan inference from Wi-Fi sensing data (estimate, never ground truth).

Commodity Wi-Fi (20 MHz, no antenna arrays) cannot image walls directly. What it *can* observe:

1. **Where people go** — the estimated trajectories accumulated over hours. Free space is where
   tracks are seen; a wall is a straight line that tracks approach from both sides but almost never
   cross; a door is a short gap in such a line where crossings concentrate.
2. **How much each static radio path is attenuated** — the empty-room RSSI of every link. Once wall
   hypotheses exist, regressing the RSSI residual (vs. a log-distance model) on the number of walls
   each link crosses gives an estimated loss per wall: ~3–8 dB supports the hypotheses, ~0 dB does not.

Assumptions, stated in the result: Manhattan layout (axis-aligned walls), single floor, enough
movement history covering the rooms (typically hours). Resolution is limited by the localisation
error (~1 m): walls are placed within about ±0.5 m.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy import ndimage

from ..domain import wall_crossings


@dataclass
class TrackPoint:
    ts: float
    track_id: str
    x: float
    y: float
    conf: float


@dataclass
class StaticLink:
    tx: Tuple[float, float]
    rx: Tuple[float, float]
    rssi: float


def _segments(points: Sequence[TrackPoint], max_dt: float = 2.5, max_step: float = 2.5, smooth: int = 5) -> np.ndarray:
    """Consecutive positions of the same track -> movement segments (N, 4)."""
    by_track: Dict[str, List[TrackPoint]] = {}
    for p in points:
        by_track.setdefault(p.track_id, []).append(p)
    segs = []
    for pts in by_track.values():
        pts.sort(key=lambda p: p.ts)
        # contiguous chunks, then a centred moving average: independent localisation errors make raw
        # tracks hop back and forth across nearby walls, smoothing keeps the real (slow) motion
        chunks, cur = [], [pts[0]]
        for a, b in zip(pts, pts[1:]):
            if 0 < b.ts - a.ts <= max_dt and np.hypot(b.x - a.x, b.y - a.y) <= max_step:
                cur.append(b)
            else:
                chunks.append(cur)
                cur = [b]
        chunks.append(cur)
        for ch in chunks:
            if len(ch) < 3:
                continue
            xy = np.array([(p.x, p.y) for p in ch])
            k = min(smooth, len(ch) if len(ch) % 2 else len(ch) - 1)
            if k >= 3:
                pad = np.pad(xy, ((k // 2, k // 2), (0, 0)), mode="edge")
                xy = np.stack([np.convolve(pad[:, j], np.ones(k) / k, mode="valid") for j in (0, 1)], axis=1)
            segs += [(a[0], a[1], b[0], b[1]) for a, b in zip(xy, xy[1:])]
    return np.array(segs, dtype=float).reshape(-1, 4)


def _line_profile(segs: np.ndarray, axis: int, c: float, edges: np.ndarray, near: float) -> Tuple[np.ndarray, np.ndarray]:
    """For the line {coord[axis] = c}: per bin along the line, number of segments crossing it and
    two-sided traffic close to it (2 x min of the segments within `near` on either side)."""
    u0, u1 = segs[:, axis], segs[:, axis + 2]
    v0, v1 = segs[:, 1 - axis], segs[:, 3 - axis]
    cross = (u0 - c) * (u1 - c) < 0
    t = np.where(cross, (c - u0) / np.where(u1 - u0 == 0, 1, u1 - u0), 0.0)
    v_cross = v0 + t * (v1 - v0)
    n_cross = np.histogram(v_cross[cross], bins=edges)[0].astype(float)
    um, vm = 0.5 * (u0 + u1), 0.5 * (v0 + v1)
    below = np.histogram(vm[(um > c - near) & (um <= c)], bins=edges)[0].astype(float)
    above = np.histogram(vm[(um > c) & (um < c + near)], bins=edges)[0].astype(float)
    # a wall must be approached from BOTH sides: the edge of the visited area (traffic on one side
    # only) also shows no crossings but is not evidence of a wall
    n_near = 2.0 * np.minimum(below, above)
    return n_cross, n_near


def _runs(mask: np.ndarray, max_gap: int = 1) -> List[Tuple[int, int]]:
    """[start, end) index runs of True, bridging gaps of at most `max_gap` bins."""
    runs, start, gap = [], None, 0
    for i, m in enumerate(list(mask) + [False] * (max_gap + 1)):
        if m:
            if start is None:
                start = i
            gap = 0
            end = i + 1
        elif start is not None:
            gap += 1
            if gap > max_gap:
                runs.append((start, end))
                start, gap = None, 0
    return runs


def estimate_floorplan(points: Sequence[TrackPoint], width: float, height: float,
                       links: Sequence[StaticLink] = (), res: float = 0.25) -> Dict[str, object]:
    pts = [p for p in points if 0 <= p.x <= width and 0 <= p.y <= height]
    nx, ny = int(round(width / res)), int(round(height / res))
    result: Dict[str, object] = {
        "width": width, "height": height, "res": res, "n_points": len(pts),
        "hours": round((max(p.ts for p in pts) - min(p.ts for p in pts)) / 3600, 2) if pts else 0.0,
        "occupancy": None, "walls": [], "doors": [], "rooms": [], "wall_loss_db": None, "quality": 0.0,
        "assumptions": [
            "Pareti assi-allineate (planimetria 'Manhattan'), un solo piano.",
            "Stima dalle traiettorie accumulate: le zone mai frequentate restano indeterminate.",
            "Posizione delle pareti incerta di circa ±0.5 m (limite della localizzazione Wi-Fi).",
        ],
        "status": "ok",
    }
    if len(pts) < 300:
        result["status"] = "dati insufficienti"
        result["message"] = f"Servono più traiettorie: {len(pts)} punti (minimo 300, consigliate alcune ore di movimento)."
        return result

    # ---------------------------------------------------------------- free space (occupancy)
    w = np.array([max(p.conf, 0.05) for p in pts])
    occ, _, _ = np.histogram2d([p.y for p in pts], [p.x for p in pts], bins=[ny, nx],
                               range=[[0, height], [0, width]], weights=w)
    occ = ndimage.gaussian_filter(occ, sigma=1.2)
    occ_n = occ / (occ.max() + 1e-12)
    free = occ_n > 0.06
    free = ndimage.binary_closing(free, iterations=2) & (occ_n > 0.02)
    result["occupancy"] = (np.clip(occ_n, 0, 1) * 255).astype(np.uint8).tolist()

    # ---------------------------------------------------------------- barrier lines
    segs = _segments(pts)
    result["n_segments"] = int(len(segs))
    if len(segs) < 200:
        result["status"] = "dati insufficienti"
        result["message"] = "Traiettorie troppo frammentate per stimare le pareti."
        return result

    near = 0.75
    candidates = []
    for axis, extent, other in ((0, width, height), (1, height, width)):
        edges = np.arange(0, other + 1e-9, res)
        for c in np.arange(1.0, extent - 1.0 + 1e-9, res):
            n_cross, n_near = _line_profile(segs, axis, c, edges, near)
            candidates.append((axis, float(c), edges, n_cross, n_near))
    # crossing probability of open space: robust over well-trafficked bins
    ratios = np.concatenate([cr[nn >= 8] / nn[nn >= 8] for _, _, _, cr, nn in candidates])
    p_open = float(np.median(ratios)) if len(ratios) else 0.3

    scored = []
    for axis, c, edges, n_cross, n_near in candidates:
        expected = n_near * p_open
        # barrier evidence per bin: traffic close to the line on record, crossings far below expected
        b = np.where(n_near >= 6, 1.0 - (n_cross + 1.0) / (expected + 1.0), 0.0)
        wall_bins = b > 0.55
        runs = [(s, e) for s, e in _runs(wall_bins) if (e - s) * res >= 1.0]
        score = float(sum(b[s:e].clip(0).sum() for s, e in runs)) * res
        if runs:
            scored.append((score, axis, c, edges, n_cross, n_near, b, runs))
    # non-maximum suppression across parallel lines (one wall per ~1 m band)
    scored.sort(key=lambda r: -r[0])
    kept: List[tuple] = []
    for r in scored:
        if r[0] < 0.75:
            break
        if any(k[1] == r[1] and abs(k[2] - r[2]) < 1.0 for k in kept):
            continue
        kept.append(r)

    walls, doors = [], []
    for score, axis, c, edges, n_cross, n_near, b, runs in kept:
        # closure: along a confirmed wall line, bins inside the visited area with (almost) no crossings
        # are taken as wall too (little traffic there, nothing contradicts it); bins where crossings
        # concentrate are openings. Extrapolated parts get a reduced confidence.
        idx = int(round(c / res))
        band = occ_n[:, max(idx - 2, 0):idx + 2].max(axis=1) if axis == 0 else occ_n[max(idx - 2, 0):idx + 2, :].max(axis=0)
        visited = band[: len(b)] > 0.03
        expected = n_near * p_open
        quiet = n_cross <= np.maximum(1.0, 0.25 * expected)
        evidence = b > 0.55
        line_wall = visited & (evidence | (quiet & (n_near < 6)))
        line_runs = [(s0, e0) for s0, e0 in _runs(line_wall) if (e0 - s0) * res >= 0.5]
        # the line needs at least one stretch of real evidence; then quiet stretches beyond its openings
        # (doors) are kept as continuation of the same wall
        if not any(evidence[s0:e0].sum() * res >= 0.75 for s0, e0 in line_runs):
            continue
        for s0, e0 in line_runs:
            lo, hi = float(edges[s0]), float(edges[e0])
            conf = float(np.mean(np.where(evidence[s0:e0], np.clip(b[s0:e0], 0, 1), 0.3)))
            seg = (c, lo, c, hi) if axis == 0 else (lo, c, hi, c)
            walls.append({"x1": round(seg[0], 2), "y1": round(seg[1], 2), "x2": round(seg[2], 2), "y2": round(seg[3], 2),
                          "confidence": round(conf, 2)})
        # doors: openings on the line where crossings concentrate (between runs or at a run's end)
        bounds = [0] + [x for r in line_runs for x in r] + [len(b)]
        for g0, g1 in zip(bounds[0::2], bounds[1::2]):
            if g1 <= g0 or not line_runs:
                continue
            seg_cross = n_cross[g0:g1]
            if seg_cross.sum() < 3:
                continue
            # opening = the central part of the gap holding most of the crossings
            cum = np.cumsum(seg_cross) / seg_cross.sum()
            lo_i, hi_i = g0 + int(np.searchsorted(cum, 0.1)), g0 + int(np.searchsorted(cum, 0.9)) + 1
            width = (hi_i - lo_i) * res
            if 0.5 <= width <= 2.5:
                mid = float(edges[lo_i] + width / 2)
                doors.append({"x": round(c if axis == 0 else mid, 2), "y": round(mid if axis == 0 else c, 2),
                              "width": round(width, 2), "crossings": int(seg_cross.sum()), "orientation": "v" if axis == 0 else "h"})
    result["walls"], result["doors"] = walls, doors

    # ---------------------------------------------------------------- rooms = free space split by walls
    blocked = np.zeros((ny, nx), bool)
    # doors are closed for the segmentation: they connect rooms, they do not merge them
    closers = walls + [{"x1": d["x"], "x2": d["x"], "y1": d["y"] - d["width"] / 2 - res, "y2": d["y"] + d["width"] / 2 + res}
                       if d["orientation"] == "v" else
                       {"y1": d["y"], "y2": d["y"], "x1": d["x"] - d["width"] / 2 - res, "x2": d["x"] + d["width"] / 2 + res}
                       for d in doors]
    for wl in closers:   # each closer is extended by one cell at both ends so that walls and doors meet
        if wl["x1"] == wl["x2"]:
            i = int(round(wl["x1"] / res))
            j0, j1 = max(int(wl["y1"] / res) - 1, 0), int(np.ceil(wl["y2"] / res)) + 1
            blocked[j0:j1, max(i - 1, 0):i + 1] = True
        else:
            j = int(round(wl["y1"] / res))
            i0, i1 = max(int(wl["x1"] / res) - 1, 0), int(np.ceil(wl["x2"] / res)) + 1
            blocked[max(j - 1, 0):j + 1, i0:i1] = True
    lab, n = ndimage.label(free & ~blocked)
    rooms = []
    for k in range(1, n + 1):
        cells = lab == k
        area = cells.sum() * res * res
        if area < 2.0:
            continue
        ys, xs = np.nonzero(cells)
        x0, x1 = xs.min() * res, (xs.max() + 1) * res
        y0, y1 = ys.min() * res, (ys.max() + 1) * res
        rooms.append({"id": f"zona-{len(rooms) + 1}", "name": f"Ambiente {len(rooms) + 1}",
                      "x": round(float(x0), 2), "y": round(float(y0), 2), "w": round(float(x1 - x0), 2), "h": round(float(y1 - y0), 2),
                      "area_m2": round(float(area), 1), "usage": round(float(occ[cells].sum() / occ.sum()), 3)})
    result["rooms"] = rooms

    # ---------------------------------------------------------------- RF cross-check: loss per wall
    if len(links) >= 6 and walls:
        W = np.array([[w_["x1"], w_["y1"], w_["x2"], w_["y2"]] for w_ in walls])
        d = np.array([max(np.hypot(l.tx[0] - l.rx[0], l.tx[1] - l.rx[1]), 0.5) for l in links])
        nw = np.array([int(wall_crossings(np.array(l.tx), np.array(l.rx), W)) for l in links], dtype=float)
        rssi = np.array([l.rssi for l in links])
        A = np.column_stack([np.ones_like(d), -10 * np.log10(d), -nw])
        if np.linalg.matrix_rank(A) == 3:
            coef, *_ = np.linalg.lstsq(A, rssi, rcond=None)
            pred = A @ coef
            r2 = 1 - np.sum((rssi - pred) ** 2) / (np.sum((rssi - rssi.mean()) ** 2) + 1e-9)
            result["wall_loss_db"] = round(float(coef[2]), 1)
            result["path_loss_exp"] = round(float(coef[1]), 2)
            result["rf_fit_r2"] = round(float(r2), 2)

    # ---------------------------------------------------------------- overall confidence
    cover = float(free.mean())
    data = min(1.0, len(segs) / 5000)
    wall_conf = float(np.mean([w_["confidence"] for w_ in walls])) if walls else 0.0
    loss = result["wall_loss_db"]
    rf_ok = loss is not None and 2.0 <= loss <= 12.0
    rf = 1.0 if rf_ok else (0.6 if loss is None else 0.35)
    result["quality"] = round(100 * data * (0.5 + 0.5 * wall_conf) * rf * min(1.0, cover / 0.4), 1)
    if not walls:
        result["verdict"] = "Nessuna parete rilevata: spazio unico o dati insufficienti."
    elif rf_ok:
        result["verdict"] = "Pareti coerenti con le traiettorie e confermate dall'attenuazione dei link."
    elif loss is None:
        result["verdict"] = "Pareti dedotte solo dalle traiettorie: verifica radio non disponibile (serve calibrazione)."
    else:
        result["verdict"] = ("Ipotesi NON confermata: i link che attraversano le pareti stimate non risultano più attenuati. "
                             "Probabile effetto dell'errore di localizzazione: non usare come planimetria.")
    result["reliable"] = bool(walls) and rf_ok and result["quality"] >= 50
    return result


def _sample(walls: Sequence[Tuple[float, float, float, float]], step: float = 0.25) -> List[Tuple[float, float, int]]:
    out = []
    for x1, y1, x2, y2 in walls:
        n = max(1, int(np.hypot(x2 - x1, y2 - y1) / step))
        vert = int(abs(x1 - x2) < 1e-6)
        out += [(x1 + (x2 - x1) * (k + 0.5) / n, y1 + (y2 - y1) * (k + 0.5) / n, vert) for k in range(n)]
    return out


def compare_to_plan(result: Dict[str, object], true_walls: Sequence[Tuple[float, float, float, float]],
                    width: float, height: float, tol: float = 0.6) -> Dict[str, object]:
    """Validation against a known plan (simulation only): interior-wall recall / precision within `tol`."""
    interior = [w for w in true_walls if not ((w[0] == w[2] and w[0] in (0.0, width)) or (w[1] == w[3] and w[1] in (0.0, height)))]
    est = [(w["x1"], w["y1"], w["x2"], w["y2"]) for w in result.get("walls", [])]
    T, E = _sample(interior), _sample(est)

    def hit(p, pool):
        return any(o == p[2] and np.hypot(p[0] - q[0], p[1] - q[1]) <= tol for q in pool for o in (q[2],))

    recall = float(np.mean([hit(p, E) for p in T])) if T else 0.0
    precision = float(np.mean([hit(p, T) for p in E])) if E else 0.0
    return {"wall_recall": round(recall, 2), "wall_precision": round(precision, 2), "tolerance_m": tol,
            "true_interior_wall_m": round(len(T) * 0.25, 1), "estimated_wall_m": round(len(E) * 0.25, 1)}
