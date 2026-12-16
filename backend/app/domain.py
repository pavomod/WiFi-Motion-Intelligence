"""Core domain objects shared by sources, the processing engine and the API.

Every record carries a ``source`` tag ("demo" | "live" | "analysis") so that
simulated and real data are never mixed in storage, analytics or exports.
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np

# 802.11n HT20 @ channel 6: 52 usable data subcarriers (ESP32 reports 64 incl. guard/null)
N_SUBCARRIERS = 52
CENTER_FREQ_HZ = 2.437e9
SUBCARRIER_SPACING_HZ = 312.5e3
WAVELENGTH_M = 299_792_458.0 / CENTER_FREQ_HZ  # ~0.123 m


@dataclass
class Room:
    id: str
    name: str
    x: float
    y: float
    w: float
    h: float

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px <= self.x + self.w and self.y <= py <= self.y + self.h


def _subtract(iv: List[Tuple[float, float]], a: float, b: float) -> List[Tuple[float, float]]:
    out = []
    for lo, hi in iv:
        if b <= lo or a >= hi:
            out.append((lo, hi))
            continue
        if a > lo:
            out.append((lo, a))
        if b < hi:
            out.append((b, hi))
    return out


def _union(iv: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    out: List[List[float]] = []
    for lo, hi in sorted(iv):
        if out and lo <= out[-1][1] + 1e-6:
            out[-1][1] = max(out[-1][1], hi)
        else:
            out.append([lo, hi])
    return [(lo, hi) for lo, hi in out]


def derive_walls(rooms: List["Room"], doors: List[Tuple[float, float, float]]) -> List[Tuple[float, float, float, float]]:
    """Axis-aligned wall segments = union of the room outlines, with the door openings cut out."""
    hor: Dict[float, List[Tuple[float, float]]] = {}
    ver: Dict[float, List[Tuple[float, float]]] = {}
    for r in rooms:
        for y in (r.y, r.y + r.h):
            hor.setdefault(round(y, 3), []).append((r.x, r.x + r.w))
        for x in (r.x, r.x + r.w):
            ver.setdefault(round(x, 3), []).append((r.y, r.y + r.h))
    walls: List[Tuple[float, float, float, float]] = []
    for y, iv in hor.items():
        iv = _union(iv)
        for dx, dy, dw in doors:
            if abs(dy - y) < 0.05:
                iv = _subtract(iv, dx - dw / 2, dx + dw / 2)
        walls += [(lo, y, hi, y) for lo, hi in iv if hi - lo > 0.05]
    for x, iv in ver.items():
        iv = _union(iv)
        for dx, dy, dw in doors:
            if abs(dx - x) < 0.05:
                iv = _subtract(iv, dy - dw / 2, dy + dw / 2)
        walls += [(x, lo, x, hi) for lo, hi in iv if hi - lo > 0.05]
    return walls


def wall_crossings(p: np.ndarray, q: np.ndarray, walls: np.ndarray) -> np.ndarray:
    """Number of wall segments crossed by each 2-D segment p[i]->q[i]. p, q: (..., 2); walls: (M, 4)."""
    if walls is None or len(walls) == 0:
        return np.zeros(p.shape[:-1], dtype=int)
    p, q = p[..., None, :], q[..., None, :]
    a, b = walls[:, :2], walls[:, 2:]

    def orient(u, v, w):
        return np.sign((v[..., 0] - u[..., 0]) * (w[..., 1] - u[..., 1]) - (v[..., 1] - u[..., 1]) * (w[..., 0] - u[..., 0]))

    hit = (orient(p, q, a) * orient(p, q, b) < 0) & (orient(a, b, p) * orient(a, b, q) < 0)
    return hit.sum(axis=-1)


@dataclass
class FloorPlan:
    name: str
    width: float
    height: float
    rooms: List[Room]
    # wall segments (x1, y1, x2, y2); derived from the room outlines minus the doors when not given
    walls: List[Tuple[float, float, float, float]] = field(default_factory=list)
    # door openings (x, y, width) lying on a wall line
    doors: List[Tuple[float, float, float]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.walls and self.rooms:
            self.walls = derive_walls(self.rooms, self.doors)

    @classmethod
    def from_dict(cls, d: dict) -> "FloorPlan":
        return cls(str(d.get("name", "Planimetria")), float(d["width"]), float(d["height"]),
                   [Room(**{k: r[k] for k in ("id", "name", "x", "y", "w", "h")}) for r in d.get("rooms", [])],
                   [tuple(map(float, w)) for w in d.get("walls", []) or []],
                   [tuple(map(float, x)) for x in d.get("doors", []) or []])

    def zone_of(self, x: float, y: float) -> Optional[str]:
        for r in self.rooms:
            if r.contains(x, y):
                return r.id
        return None

    def room_name(self, zone_id: Optional[str]) -> str:
        for r in self.rooms:
            if r.id == zone_id:
                return r.name
        return "Fuori zona"

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "width": self.width,
            "height": self.height,
            "rooms": [asdict(r) for r in self.rooms],
            "walls": [list(w) for w in self.walls],
            "doors": [list(x) for x in self.doors],
        }


@dataclass
class Node:
    id: str
    name: str
    kind: str            # router | ap | esp32 | sensor | receiver | host
    role: str            # tx | rx | txrx
    x: float = 0.0
    y: float = 0.0
    z: float = 1.0
    ip: str = ""
    mac: str = ""
    status: str = "offline"       # online | degraded | offline | pending
    rssi: Optional[float] = None  # last RSSI seen (dBm)
    sample_rate_hz: float = 0.0   # measured packet rate
    csi_capable: bool = False
    csi_active: bool = False
    last_seen: Optional[float] = None
    firmware: str = ""
    clock_offset_ms: Optional[float] = None
    registered: bool = True
    source: str = "demo"
    notes: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class LinkFrames:
    """A batch of consecutive packets observed on one TX->RX link."""
    link_id: str
    tx: str
    rx: str
    t: np.ndarray                       # (n,) unix seconds
    rssi: np.ndarray                    # (n,) dBm
    csi: Optional[np.ndarray] = None    # (n, K) complex, None when only RSSI is available

    @property
    def has_csi(self) -> bool:
        return self.csi is not None and self.csi.size > 0


@dataclass
class Event:
    type: str            # track_new | track_lost | zone_enter | zone_exit | motion_start | motion_end | anomaly | transient | node | system | calibration
    message: str
    severity: str = "info"   # info | warning | alert
    zone: Optional[str] = None
    track_id: Optional[str] = None
    confidence: Optional[float] = None
    source: str = "demo"
    ts: float = field(default_factory=time.time)
    id: Optional[int] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class GroundTruthEntity:
    """Only produced by the simulator; used to validate the estimator in demo mode."""
    id: str
    category: str
    x: float
    y: float
    vx: float
    vy: float
    activity: str
