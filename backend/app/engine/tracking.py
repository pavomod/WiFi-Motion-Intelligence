"""Temporal multi-target tracking of anonymous detections.

* Constant-velocity Kalman filter per track (state x, y, vx, vy).
* Global nearest-neighbour association (Hungarian algorithm, SciPy) with a
  Mahalanobis gate (χ² 2-dof, 99%).
* Track life-cycle: tentative -> confirmed (M-of-N hits) -> coasting -> deleted.
  Confirmed tracks represent *persistent* events; tentative tracks that die
  young are reported as *occasional* signal variations.

Track IDs are temporary ("T-0001"…), regenerated for every new appearance and
never linked to personal identities.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional, Tuple

import numpy as np
from scipy.optimize import linear_sum_assignment

from .fusion import Detection

GATE_CHI2 = 9.21


@dataclass
class Track:
    id: str
    x: np.ndarray                 # (4,) state
    P: np.ndarray                 # (4,4)
    born: float
    last_update: float
    hits: int = 1
    misses: int = 0
    age_updates: int = 1
    confirmed: bool = False
    hit_log: Deque[int] = field(default_factory=lambda: deque([1], maxlen=10))
    history: Deque[Tuple[float, float, float]] = field(default_factory=lambda: deque(maxlen=900))
    zone: Optional[str] = None
    support: int = 0
    strength: float = 0.0
    doppler_speed: float = 0.0
    mean_z: float = 0.0
    sigma: float = 1.0
    activity: str = "—"
    category: str = "non classificata"
    category_p: Optional[float] = None
    meas_cov: np.ndarray = field(default_factory=lambda: np.eye(2) * 0.25)

    @property
    def speed(self) -> float:
        return float(math.hypot(self.x[2], self.x[3]))

    @property
    def heading_deg(self) -> Optional[float]:
        if self.speed < 0.15:
            return None
        # 0° = +x (east), counter-clockwise, in floor-plan coordinates
        return float((math.degrees(math.atan2(self.x[3], self.x[2])) + 360) % 360)

    def confidence(self) -> float:
        hit_ratio = sum(self.hit_log) / len(self.hit_log)
        pos_unc = float(np.trace(self.P[:2, :2]))
        return float(np.clip(hit_ratio * math.exp(-pos_unc / 1.5) * min(1.0, self.support / 3 + 0.2), 0, 1))

    def ellipse(self) -> Tuple[float, float, float]:
        """1-sigma uncertainty ellipse (semi-axis a, b in m, angle deg)."""
        vals, vecs = np.linalg.eigh(self.P[:2, :2])
        vals = np.clip(vals, 1e-6, None)
        ang = math.degrees(math.atan2(vecs[1, 1], vecs[0, 1]))
        return float(math.sqrt(vals[1])), float(math.sqrt(vals[0])), float(ang)


class MultiTargetTracker:
    def __init__(self, q_accel: float = 0.9, confirm_hits: int = 3, max_miss_tentative: int = 3,
                 max_miss_confirmed: int = 30, bounds: Optional[Tuple[float, float]] = None):
        self.q = q_accel
        self.bounds = bounds          # (width, height) of the floor plan, or None
        self.confirm_hits = confirm_hits
        self.max_miss_t = max_miss_tentative
        self.max_miss_c = max_miss_confirmed
        self.tracks: List[Track] = []
        self._counter = 0
        self._last_t: Optional[float] = None

    def reset(self) -> None:
        self.tracks.clear()
        self._last_t = None

    def _new_id(self) -> str:
        self._counter += 1
        return f"T-{self._counter:04d}"

    def _predict(self, tr: Track, dt: float) -> None:
        F = np.eye(4)
        F[0, 2] = F[1, 3] = dt
        G = np.array([[dt * dt / 2, 0], [0, dt * dt / 2], [dt, 0], [0, dt]])
        Q = G @ G.T * self.q ** 2
        tr.x = F @ tr.x
        tr.P = F @ tr.P @ F.T + Q
        # floor-plan speed sanity cap (humans indoor rarely exceed 2.5 m/s)
        sp = math.hypot(tr.x[2], tr.x[3])
        if sp > 2.5:
            tr.x[2:] *= 2.5 / sp
        # people stay inside the monitored area: clamp position, stop outward motion
        if self.bounds is not None:
            for k, hi in ((0, self.bounds[0]), (1, self.bounds[1])):
                if tr.x[k] < 0 or tr.x[k] > hi:
                    tr.x[k] = min(max(tr.x[k], 0.0), hi)
                    tr.x[k + 2] = 0.0

    @staticmethod
    def _update(tr: Track, z: np.ndarray, R: np.ndarray) -> None:
        H = np.zeros((2, 4))
        H[0, 0] = H[1, 1] = 1
        S = H @ tr.P @ H.T + R
        K = tr.P @ H.T @ np.linalg.inv(S)
        tr.x = tr.x + K @ (z - H @ tr.x)
        tr.P = (np.eye(4) - K @ H) @ tr.P

    def step(self, now: float, detections: List[Detection]) -> Tuple[List[Track], List[Track], List[Track]]:
        """Returns (newly_confirmed, deleted_confirmed, deleted_tentative)."""
        dt = 0.2 if self._last_t is None else float(np.clip(now - self._last_t, 0.01, 2.0))
        self._last_t = now
        for tr in self.tracks:
            self._predict(tr, dt)

        H = np.zeros((2, 4))
        H[0, 0] = H[1, 1] = 1
        n_t, n_d = len(self.tracks), len(detections)
        assigned_t, assigned_d = set(), set()
        if n_t and n_d:
            cost = np.full((n_t, n_d), 1e6)
            for i, tr in enumerate(self.tracks):
                for j, d in enumerate(detections):
                    S = H @ tr.P @ H.T + d.cov
                    r = np.array([d.x, d.y]) - tr.x[:2]
                    m2 = float(r @ np.linalg.solve(S, r))
                    if m2 < GATE_CHI2:
                        cost[i, j] = m2
            ri, ci = linear_sum_assignment(cost)
            for i, j in zip(ri, ci):
                if cost[i, j] < 1e6:
                    assigned_t.add(i)
                    assigned_d.add(j)
                    tr, d = self.tracks[i], detections[j]
                    self._update(tr, np.array([d.x, d.y]), d.cov)
                    tr.hits += 1
                    tr.misses = 0
                    tr.hit_log.append(1)
                    tr.last_update = now
                    tr.support, tr.strength = d.support, d.strength
                    tr.doppler_speed = 0.7 * tr.doppler_speed + 0.3 * d.doppler_speed
                    tr.mean_z = d.mean_z
                    tr.meas_cov = d.cov
                    tr.sigma = float(math.sqrt(max(np.linalg.eigvalsh(d.cov))))

        newly_confirmed: List[Track] = []
        for i, tr in enumerate(self.tracks):
            tr.age_updates += 1
            if i not in assigned_t:
                tr.misses += 1
                tr.hit_log.append(0)
                tr.x[2:] *= 0.8          # coasting: an undetected target is most likely slowing / standing still
            if not tr.confirmed and tr.hits >= self.confirm_hits and sum(tr.hit_log) >= self.confirm_hits:
                tr.confirmed = True
                newly_confirmed.append(tr)
            tr.history.append((round(now, 2), round(float(tr.x[0]), 2), round(float(tr.x[1]), 2)))

        for j, d in enumerate(detections):
            if j in assigned_d:
                continue
            x = np.array([d.x, d.y, 0.0, 0.0])
            P = np.diag([d.cov[0, 0], d.cov[1, 1], 1.0, 1.0])
            tr = Track(self._new_id(), x, P, born=now, last_update=now, support=d.support, strength=d.strength,
                       doppler_speed=d.doppler_speed, mean_z=d.mean_z, meas_cov=d.cov)
            tr.history.append((round(now, 2), round(d.x, 2), round(d.y, 2)))
            self.tracks.append(tr)

        del_c, del_t, keep = [], [], []
        for tr in self.tracks:
            if tr.confirmed and tr.misses > self.max_miss_c:
                del_c.append(tr)
            elif not tr.confirmed and (tr.misses > self.max_miss_t or (tr.age_updates > 8 and not tr.confirmed)):
                del_t.append(tr)
            else:
                keep.append(tr)
        self.tracks = keep
        return newly_confirmed, del_c, del_t

    def confirmed(self) -> List[Track]:
        return [t for t in self.tracks if t.confirmed]
