"""DEMO MODE: physics-inspired simulator of a multi-node Wi-Fi sensing deployment.

Nothing here is used outside demo mode. The simulator emits the same
``LinkFrames`` a real ESP32 network would emit, so the whole processing chain
(DSP -> detection -> fusion -> tracking) runs unchanged on simulated data.

Channel model per TX->RX link and subcarrier k (frequency f_k):

    H_k(t) = a_LOS * B(t) * e^{-j2πf_k d0/c}           (line of sight, B = body blockage)
           + Σ_m a_m e^{-j2πf_k L_m/c + jφ_m}          (static multipath, fixed per link)
           + Σ_e g·rcs_e/(d1 d2) e^{-j2πf_k (d1+d2)/c} (reflection on each moving entity)
           + n_k(t)                                    (thermal noise)

then hardware impairments are applied per packet: random common phase
(CFO), linear phase slope across subcarriers (STO/SFO), AGC gain jitter,
packet loss and occasional narrow-band interference bursts on single links
(used to exercise false-positive rejection in the fusion stage).
"""
from __future__ import annotations

import math
import zlib
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np

from ..domain import (
    CENTER_FREQ_HZ,
    N_SUBCARRIERS,
    SUBCARRIER_SPACING_HZ,
    FloorPlan,
    GroundTruthEntity,
    LinkFrames,
    Node,
    Room,
    wall_crossings,
)
from .base import DataSource

C = 299_792_458.0
K_IDX = np.arange(N_SUBCARRIERS) - N_SUBCARRIERS // 2
FREQS = CENTER_FREQ_HZ + K_IDX * SUBCARRIER_SPACING_HZ


def demo_floorplan() -> FloorPlan:
    rooms = [
        Room("ingresso", "Ingresso", 0.0, 0.0, 3.0, 4.0),
        Room("disimpegno", "Disimpegno", 0.0, 4.0, 3.0, 5.0),
        Room("soggiorno", "Soggiorno", 3.0, 0.0, 6.0, 5.0),
        Room("camera", "Camera", 3.0, 5.0, 6.0, 4.0),
        Room("cucina", "Cucina", 9.0, 0.0, 5.0, 4.0),
        Room("ufficio", "Ufficio", 9.0, 4.0, 5.0, 5.0),
    ]
    doors = [
        (1.5, 0.0, 1.0),    # ingresso dall'esterno
        (3.0, 2.0, 0.9),    # ingresso -> soggiorno
        (1.5, 4.0, 0.9),    # ingresso -> disimpegno
        (3.0, 7.0, 0.9),    # disimpegno -> camera
        (9.0, 2.0, 1.2),    # soggiorno -> cucina
        (11.5, 4.0, 0.9),   # cucina -> ufficio
    ]
    return FloorPlan(name="Appartamento demo (14 × 9 m)", width=14.0, height=9.0, rooms=rooms, doors=doors)


WALL_LOSS_DB = 4.5                       # interior wall at 2.4 GHz (plasterboard / light brick)
WALL_AMP = 10 ** (-WALL_LOSS_DB / 20)


def demo_nodes(config: str) -> List[Node]:
    now = time.time()
    if config == "A":
        return [
            Node("AP-01", "Router principale", "router", "tx", 1.5, 0.3, 2.2, "192.168.1.1", "a4:91:b1:00:00:01",
                 "online", sample_rate_hz=10.0, csi_capable=False, last_seen=now, firmware="ISP stock", source="demo",
                 notes="Router commerciale: espone solo RSSI dei beacon"),
            Node("AP-02", "Access point mesh", "ap", "tx", 11.0, 8.7, 2.2, "192.168.1.2", "a4:91:b1:00:00:02",
                 "online", sample_rate_hz=10.0, csi_capable=False, last_seen=now, firmware="mesh 3.1", source="demo"),
            Node("HOST", "PC ricevitore", "host", "rx", 6.0, 4.0, 0.8, "192.168.1.50", "3c:22:fb:00:00:50",
                 "online", sample_rate_hz=10.0, csi_capable=False, last_seen=now, firmware="netsh/iw scan", source="demo",
                 notes="Scheda Wi-Fi standard: nessun accesso CSI"),
        ]
    tx = [
        Node("AP-01", "Router principale", "router", "tx", 1.5, 0.3, 2.2, "192.168.1.1", "a4:91:b1:00:00:01",
             "online", sample_rate_hz=50.0, csi_capable=True, csi_active=True, last_seen=now, firmware="ISP stock",
             source="demo", notes="Trasmettitore: traffico a 50 Hz catturato dai nodi ESP32"),
    ]
    # ESP32 mesh: every node both transmits (broadcast at 50 Hz) and captures CSI from the others
    pos = [(0.3, 8.7, 1.0), (6.0, 0.3, 1.0), (13.7, 0.3, 1.0), (13.7, 8.7, 1.0), (7.0, 8.7, 1.0), (0.3, 4.5, 1.0), (9.0, 4.5, 1.2)]
    rx = [
        Node(f"ESP-{i + 1:02d}", f"Nodo ESP32 {i + 1}", "esp32", "txrx", x, y, z, f"192.168.1.{70 + i}",
             f"24:6f:28:00:01:{i:02x}", "online", sample_rate_hz=50.0, csi_capable=True, csi_active=True,
             last_seen=now, firmware="esp-csi 1.4", source="demo")
        for i, (x, y, z) in enumerate(pos)
    ]
    return tx + rx


@dataclass
class _Entity:
    id: str
    category: str          # persona | oggetto
    pos: np.ndarray        # (3,)
    speed: float
    rcs: float             # relative reflectivity
    target: Optional[np.ndarray] = None
    path: List[np.ndarray] = field(default_factory=list)   # door waypoints towards target
    pause_until: float = 0.0
    leaving: bool = False
    vel: np.ndarray = field(default_factory=lambda: np.zeros(3))
    breath_phase: float = 0.0
    breath_dir: np.ndarray = field(default_factory=lambda: np.array([1.0, 0.0, 0.0]))

    def activity(self, now: float) -> str:
        if now < self.pause_until or np.linalg.norm(self.vel) < 0.05:
            return "stazionario"
        if self.category == "oggetto":
            return "movimento lento"
        return "camminata" if self.speed < 1.5 else "movimento rapido"


class Simulator(DataSource):
    kind = "demo"

    def __init__(self, config: str = "B", seed: int = 7, fs: float = 50.0, max_people: int = 3, clock=None):
        self.clock = clock or time.time
        self.config = config
        self.rng = np.random.default_rng(seed)
        self.fp = demo_floorplan()
        self._walls = np.array(self.fp.walls, dtype=float)
        self._door_graph = self._build_door_graph()
        self._nodes: Dict[str, Node] = {n.id: n for n in demo_nodes(config)}
        self._pending: Dict[str, Node] = {}
        self.fs = 10.0 if config == "A" else fs
        self.nominal_rate_hz = self.fs
        self.max_people = max_people
        self.entities: List[_Entity] = []
        self._eid = 0
        self._lock = threading.Lock()
        self._last_t: Optional[float] = None
        self._empty_room_until = self.clock() + 10.0   # start empty -> automatic calibration window
        self._forced_empty = False
        self._bursts: Dict[str, float] = {}
        self._offline: Dict[str, float] = {}
        self._static: Dict[str, Tuple[np.ndarray, np.ndarray]] = {}
        self._clock_offsets = {nid: float(self.rng.normal(0, 4)) for nid in self._nodes}
        self.entrance = np.array([1.5, 0.8, 1.0])
        self.running = False

    # ------------------------------------------------------------------ API
    def start(self) -> None:
        self.running = True
        self._last_t = self.clock()

    def stop(self) -> None:
        self.running = False

    def floorplan(self) -> FloorPlan:
        return self.fp

    def nodes(self) -> List[Node]:
        return list(self._nodes.values()) + list(self._pending.values())

    def capabilities(self) -> Dict[str, object]:
        if self.config == "A":
            return {
                "csi": False, "rssi": True, "localization": False,
                "limitations": [
                    "Configurazione A: hardware Wi-Fi standard, disponibile solo RSSI (nessun CSI).",
                    "Tutti i link convergono su un unico ricevitore: geometria insufficiente per localizzare.",
                    "Rilevamento limitato a presenza/movimento globale e link interessato; nessun tracking spaziale.",
                    "Frequenza di campionamento bassa (beacon ~10 Hz): velocità e direzione non stimabili.",
                ],
            }
        return {
            "csi": True, "rssi": True, "localization": True,
            "limitations": [
                "Localizzazione probabilistica (imaging tomografico dei link): incertezza tipica 0.5–1.2 m.",
                "Entità vicine (< ~1.5 m) possono fondersi in un'unica traccia.",
                "Classificazione persona/oggetto non disponibile senza modello addestrato.",
            ],
        }

    def ground_truth(self) -> List[GroundTruthEntity]:
        now = self.clock()
        with self._lock:
            return [
                GroundTruthEntity(e.id, e.category, float(e.pos[0]), float(e.pos[1]), float(e.vel[0]), float(e.vel[1]), e.activity(now))
                for e in self.entities
            ]

    def set_empty_room(self, empty: bool) -> None:
        with self._lock:
            self._forced_empty = empty
            if empty:
                self.entities.clear()

    def discover(self) -> List[Node]:
        """Simulate finding ESP32 nodes that announce themselves but are not yet registered."""
        if self.config == "A":
            return []
        if not self._pending:
            k = int(self.rng.integers(1, 3))
            for i in range(k):
                nid = f"ESP32-{int(self.rng.integers(0x1000, 0xFFFF)):04X}"
                self._pending[nid] = Node(
                    nid, f"Nuovo nodo {nid}", "esp32", "rx", 0.0, 0.0, 1.0, f"192.168.1.{90 + len(self._pending)}",
                    f"24:6f:28:aa:{i:02x}:{int(self.rng.integers(0, 255)):02x}", "pending", rssi=float(self.rng.integers(-72, -48)),
                    sample_rate_hz=0.0, csi_capable=True, csi_active=False, last_seen=self.clock(), firmware="esp-csi 1.4",
                    registered=False, source="demo",
                )
        return list(self._pending.values())

    def register_node(self, node: Node) -> Node:
        with self._lock:
            pending = self._pending.pop(node.id, None)
            base = pending or node
            base.x, base.y, base.z = node.x, node.y, node.z
            base.name = node.name or base.name or base.id
            base.role = node.role or base.role
            base.registered = True
            base.status = "online"
            base.csi_active = base.csi_capable and self.config == "B"
            base.sample_rate_hz = self.fs
            base.last_seen = self.clock()
            base.source = "demo"
            self._nodes[base.id] = base
            self._clock_offsets[base.id] = float(self.rng.normal(0, 4))
            self._static.clear()
            return base

    def update_node(self, node_id: str, **fields) -> Node:
        with self._lock:
            n = self._nodes.get(node_id) or self._pending.get(node_id)
            if n is None:
                raise KeyError(node_id)
            for k, v in fields.items():
                if v is not None and hasattr(n, k):
                    setattr(n, k, v)
            self._static.clear()  # geometry changed -> rebuild static channel
            return n

    def remove_node(self, node_id: str) -> None:
        with self._lock:
            if self._nodes.pop(node_id, None) is None and self._pending.pop(node_id, None) is None:
                raise KeyError(node_id)

    def time_sync(self) -> Dict[str, float]:
        """Emulates an NTP-like exchange: offsets shrink to sub-millisecond after sync."""
        res = {}
        for nid, n in self._nodes.items():
            before = self._clock_offsets.get(nid, 0.0)
            after = float(self.rng.normal(0, 0.3))
            self._clock_offsets[nid] = after
            n.clock_offset_ms = round(after, 2)
            res[nid] = round(before, 2)
        return res

    # --------------------------------------------------------- simulation
    def _links(self) -> List[Tuple[Node, Node]]:
        txs = [n for n in self._nodes.values() if n.role in ("tx", "txrx") and n.registered]
        rxs = [n for n in self._nodes.values() if n.role in ("rx", "txrx") and n.registered]
        # reciprocal pairs between transceivers are measured once (tx id < rx id)
        return [(t, r) for t in txs for r in rxs if t.id != r.id and not (t.role == r.role == 'txrx' and t.id > r.id)]

    def _build_door_graph(self) -> Dict[str, List[Tuple[str, np.ndarray, np.ndarray]]]:
        """room -> [(neighbour room, waypoint on this side, waypoint on the other side)] through doors."""
        g: Dict[str, List[Tuple[str, np.ndarray, np.ndarray]]] = {r.id: [] for r in self.fp.rooms}
        for dx, dy, _w in self.fp.doors:
            vertical = any(abs(w[0] - dx) < 0.05 and w[0] == w[2] for w in self.fp.walls) or dx in (0.0, self.fp.width)
            n = np.array([1.0, 0.0]) if vertical else np.array([0.0, 1.0])
            a, b = np.array([dx, dy]) - 0.4 * n, np.array([dx, dy]) + 0.4 * n
            ra, rb = self.fp.zone_of(*a), self.fp.zone_of(*b)
            if ra and rb and ra != rb:
                g[ra].append((rb, np.r_[a, 1.0], np.r_[b, 1.0]))
                g[rb].append((ra, np.r_[b, 1.0], np.r_[a, 1.0]))
        return g

    def _route(self, start: np.ndarray, goal: np.ndarray) -> List[np.ndarray]:
        """Waypoints through the doors (BFS over the room graph); straight line inside one room."""
        ra, rb = self.fp.zone_of(start[0], start[1]), self.fp.zone_of(goal[0], goal[1])
        if ra is None or rb is None or ra == rb:
            return []
        prev: Dict[str, Tuple[str, np.ndarray, np.ndarray]] = {ra: ("", start, start)}
        queue = [ra]
        while queue:
            cur = queue.pop(0)
            if cur == rb:
                break
            for nb, wa, wb in self._door_graph.get(cur, []):
                if nb not in prev:
                    prev[nb] = (cur, wa, wb)
                    queue.append(nb)
        if rb not in prev:
            return []
        pts: List[np.ndarray] = []
        cur = rb
        while cur != ra:
            p, wa, wb = prev[cur]
            pts = [wa.copy(), wb.copy()] + pts
            cur = p
        return pts

    def _set_target(self, e: "_Entity", target: np.ndarray) -> None:
        e.target = target
        e.path = self._route(e.pos, target)

    def _random_point(self) -> np.ndarray:
        room = self.fp.rooms[int(self.rng.integers(len(self.fp.rooms)))]
        m = 0.5
        return np.array([self.rng.uniform(room.x + m, room.x + room.w - m), self.rng.uniform(room.y + m, room.y + room.h - m), 1.0])

    def _spawn(self, category: str = "persona", at_entrance: bool = True) -> None:
        self._eid += 1
        if category == "persona":
            speed = float(self.rng.uniform(0.6, 1.35)) if self.rng.random() > 0.1 else float(self.rng.uniform(1.6, 2.2))
            rcs = float(self.rng.uniform(0.9, 1.2))
        else:
            speed, rcs = 0.3, 0.45
        pos = self.entrance.copy() if at_entrance else self._random_point()
        d = self.rng.normal(size=3)
        d[2] = 0
        e = _Entity(
            id=f"GT-{self._eid}", category=category, pos=pos, speed=speed, rcs=rcs,
            breath_phase=float(self.rng.uniform(0, 2 * np.pi)), breath_dir=d / (np.linalg.norm(d) + 1e-9),
        )
        self._set_target(e, self._random_point())
        self.entities.append(e)

    def _step_entities(self, now: float, dt: float) -> None:
        empty = self._forced_empty or now < self._empty_room_until
        if empty:
            self.entities.clear()
            return
        people = [e for e in self.entities if e.category == "persona"]
        if len(people) < self.max_people and self.rng.random() < (0.25 if not people else 0.012) * dt:
            self._spawn("persona")
        if not any(e.category == "oggetto" for e in self.entities) and self.rng.random() < 0.01 * dt:
            self._spawn("oggetto", at_entrance=False)
        for e in list(self.entities):
            if now < e.pause_until:
                e.vel = np.zeros(3)
                continue
            goal = e.path[0] if e.path else e.target
            delta = goal - e.pos
            dist = float(np.linalg.norm(delta[:2]))
            if dist < 0.15 and e.path:
                e.path.pop(0)
                continue
            if dist < 0.15:
                if e.leaving:
                    self.entities.remove(e)
                    continue
                e.pause_until = now + float(self.rng.uniform(3, 25 if e.category == "persona" else 4))
                if e.category == "oggetto" and self.rng.random() < 0.15:
                    self.entities.remove(e)
                    continue
                if e.category == "persona" and self.rng.random() < 0.08:
                    e.leaving = True
                    self._set_target(e, self.entrance.copy())
                else:
                    self._set_target(e, self._random_point())
                e.vel = np.zeros(3)
                continue
            v = delta / max(dist, 1e-6) * e.speed
            v[2] = 0
            step = min(e.speed * dt, dist)
            e.vel = v
            e.pos = e.pos + v / e.speed * step

    def _static_channel(self, tx: Node, rx: Node) -> Tuple[np.ndarray, np.ndarray]:
        key = f"{tx.id}->{rx.id}"
        if key not in self._static:
            r = np.random.default_rng(zlib.crc32(key.encode()))
            d0 = math.dist((tx.x, tx.y, tx.z), (rx.x, rx.y, rx.z))
            lengths = d0 + r.uniform(1.0, 12.0, size=6)
            amps = r.uniform(0.25, 0.6, size=6) / lengths
            phases = r.uniform(0, 2 * np.pi, size=6)
            h = np.sum(amps[:, None] * np.exp(-2j * np.pi * FREQS[None, :] * lengths[:, None] / C + 1j * phases[:, None]), axis=0)
            n_walls = int(wall_crossings(np.array([tx.x, tx.y]), np.array([rx.x, rx.y]), self._walls))
            self._static[key] = (h, np.array([d0, WALL_AMP ** n_walls]))
        return self._static[key]

    def read(self) -> List[LinkFrames]:
        if not self.running:
            return []
        now = self.clock()
        with self._lock:
            t0 = self._last_t or now
            span = min(now - t0, 1.0)
            n = int(span * self.fs)
            if n <= 0:
                return []
            self._last_t = t0 + n / self.fs if now - t0 <= 1.0 else now
            ts = (now - span) + (np.arange(n) + 1) / self.fs
            pos0 = {e.id: e.pos.copy() for e in self.entities}
            self._step_entities(now, span)
            ents = list(self.entities)
            # positions per sample (n, E, 3): linear interpolation + breathing / body sway micro-motion
            if ents:
                P = np.zeros((n, len(ents), 3))
                frac = (np.arange(n) + 1)[:, None] / n
                for j, e in enumerate(ents):
                    p0 = pos0.get(e.id, e.pos)
                    base = p0[None, :] + (e.pos - p0)[None, :] * frac
                    micro = (0.006 * np.sin(2 * np.pi * 0.25 * ts + e.breath_phase)[:, None] * e.breath_dir[None, :]
                             + 0.025 * np.sin(2 * np.pi * 0.07 * ts + 2 * e.breath_phase)[:, None] * np.array([e.breath_dir[1], -e.breath_dir[0], 0.0]))  # breathing + postural sway
                    if np.linalg.norm(e.vel) > 0.05:
                        micro = micro + 0.03 * np.sin(2 * np.pi * 1.8 * ts + e.breath_phase)[:, None] * np.array([0, 0, 1.0])
                    P[:, j, :] = base + micro
                rcs = np.array([e.rcs for e in ents])
            else:
                P, rcs = np.zeros((n, 0, 3)), np.zeros(0)

            # node outages (rare) to exercise error handling
            for node in self._nodes.values():
                if node.id in self._offline and now > self._offline[node.id]:
                    del self._offline[node.id]
                if self.config == "B" and node.kind == "esp32" and node.id not in self._offline and self.rng.random() < 0.00004:
                    self._offline[node.id] = now + float(self.rng.uniform(4, 12))
                node.status = "offline" if node.id in self._offline else "online"
                if node.status == "online":
                    node.last_seen = now
                    node.sample_rate_hz = self.fs * float(self.rng.uniform(0.95, 1.0))

            out: List[LinkFrames] = []
            for tx, rx in self._links():
                if tx.id in self._offline or rx.id in self._offline:
                    continue
                link_id = f"{tx.id}->{rx.id}"
                T = np.array([tx.x, tx.y, tx.z])
                R = np.array([rx.x, rx.y, rx.z])
                h_static, d0a = self._static_channel(tx, rx)
                d0 = float(d0a[0])
                a_los = float(d0a[1]) / d0          # free-space LOS x wall attenuation
                block = np.ones(n)
                H = np.tile(h_static, (n, 1)).astype(complex)
                if len(ents):
                    d1 = np.linalg.norm(P - T[None, None, :], axis=2)
                    d2 = np.linalg.norm(P - R[None, None, :], axis=2)
                    L = d1 + d2
                    # walls between the body and either end attenuate the reflected path
                    nw = (wall_crossings(np.broadcast_to(T[:2], P[..., :2].shape), P[..., :2], self._walls)
                          + wall_crossings(P[..., :2], np.broadcast_to(R[:2], P[..., :2].shape), self._walls))
                    amp = 0.10 * rcs[None, :] / (d1 * d2) * WALL_AMP ** nw
                    # (n,E,K) reflections summed over entities
                    H += np.sum(amp[:, :, None] * np.exp(-2j * np.pi * FREQS[None, None, :] * L[:, :, None] / C), axis=1)
                    excess = L - d0
                    block = np.prod(1.0 - 0.55 * rcs[None, :] * np.exp(-np.clip(excess, 0, None) / 0.08), axis=1)
                H += (a_los * block)[:, None] * np.exp(-2j * np.pi * FREQS[None, :] * d0 / C)
                # narrow-band interference burst on a single link (false-positive bait)
                if link_id not in self._bursts and self.rng.random() < 0.002 * span:
                    self._bursts[link_id] = now + float(self.rng.uniform(0.3, 0.8))
                if link_id in self._bursts:
                    if now > self._bursts[link_id]:
                        del self._bursts[link_id]
                    else:
                        H *= (1 + 0.6 * self.rng.standard_normal((n, 1)))
                # thermal noise
                sig = np.sqrt(np.mean(np.abs(h_static) ** 2) + a_los ** 2)
                H += sig * 10 ** (-28 / 20) / np.sqrt(2) * (self.rng.standard_normal(H.shape) + 1j * self.rng.standard_normal(H.shape))
                power = np.sum(np.abs(H) ** 2, axis=1)
                rssi = np.round(10 * np.log10(power) - 52 + self.rng.normal(0, 0.4, n))
                # hardware impairments (per packet)
                cfo = self.rng.uniform(0, 2 * np.pi, (n, 1))
                sto = self.rng.normal(0, 0.06, (n, 1)) * K_IDX[None, :]
                agc = 10 ** (self.rng.normal(0, 0.3, (n, 1)) / 20)
                H = H * agc * np.exp(1j * (cfo + sto))
                keep = self.rng.random(n) > 0.03  # 3% packet loss
                if not keep.any():
                    continue
                if self.config == "A":
                    out.append(LinkFrames(link_id, tx.id, rx.id, ts[keep], rssi[keep], None))
                else:
                    out.append(LinkFrames(link_id, tx.id, rx.id, ts[keep], rssi[keep], H[keep]))
                rx.rssi = float(rssi[keep][-1])
            return out
