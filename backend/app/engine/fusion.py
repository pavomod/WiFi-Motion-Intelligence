"""Multi-node Sensor Fusion.

Combines per-link motion scores into a probabilistic spatial picture using a
regularised back-projection in the spirit of Radio Tomographic Imaging (RTI,
Wilson & Patwari 2010): a moving body perturbs mostly the links whose Fresnel
ellipsoid it occupies, so every cell of the floor-plan grid accumulates the
scores of the links whose ellipse covers it.

Outputs per tick:
* a normalised activity image (heat map) over the grid;
* detections = image peaks supported by >= ``min_support`` simultaneous links,
  each with a position estimate, a 2×2 covariance and a confidence;
* transients = activations seen on a single link only (rejected as probable
  interference / false positives).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
from scipy import ndimage

from ..domain import FloorPlan, Node


@dataclass
class Detection:
    x: float
    y: float
    cov: np.ndarray           # 2x2
    strength: float
    support: int              # number of links agreeing
    confidence: float
    links: List[str] = field(default_factory=list)
    doppler_speed: float = 0.0
    mean_z: float = 0.0


@dataclass
class FusionResult:
    image: Optional[np.ndarray]
    detections: List[Detection]
    transients: List[str]            # link ids with isolated activation
    active_links: List[str]
    motion_global: bool
    motion_intensity: float          # mean positive z over links
    zone_activity: Dict[str, float]
    localization: bool


class SensorFusion:
    def __init__(self, fp: FloorPlan, res: float = 0.25, lambda_w: float = 0.25, lambda_s: float = 1.5,
                 beta: float = 0.35, min_support: int = 2, max_targets: int = 4):
        self.fp = fp
        self.res = res
        self.lambda_w = lambda_w
        self.lambda_s = lambda_s
        self.beta = beta
        self.min_support = min_support
        self.max_targets = max_targets
        self.Fn: Optional[np.ndarray] = None       # column-normalised response matrix
        self.nx = int(np.ceil(fp.width / res))
        self.ny = int(np.ceil(fp.height / res))
        xs = (np.arange(self.nx) + 0.5) * res
        ys = (np.arange(self.ny) + 0.5) * res
        self.gx, self.gy = np.meshgrid(xs, ys)     # (ny, nx)
        self.link_ids: List[str] = []
        self.groups: List[List[str]] = []
        self.W: Optional[np.ndarray] = None        # (L, ny*nx)
        self._geom_key = ""
        self.zone_masks = {r.id: ((self.gx >= r.x) & (self.gx <= r.x + r.w) & (self.gy >= r.y) & (self.gy <= r.y + r.h)).ravel()
                           for r in fp.rooms}
        self.heat_acc = np.zeros((self.ny, self.nx))

    # ---------------------------------------------------------- geometry
    def update_geometry(self, nodes: Dict[str, Node], link_ids: List[str]) -> None:
        key = "|".join(sorted(link_ids)) + "|" + "|".join(f"{n.id}:{n.x:.2f},{n.y:.2f}" for n in sorted(nodes.values(), key=lambda n: n.id))
        if key == self._geom_key:
            return
        self._geom_key = key
        rows, ids, groups = [], [], []
        px, py = self.gx.ravel(), self.gy.ravel()
        # Reciprocal links (A->B and B->A, e.g. an ESP32 mesh where every node also transmits) cross the
        # same physical path: fuse them as ONE measurement, otherwise a single perturbed path would count
        # as two independent supporting links and inflate both the evidence and the detection count.
        pairs: Dict[frozenset, List[str]] = {}
        for lid in link_ids:
            tx, rx = lid.split("->", 1)
            pairs.setdefault(frozenset((tx, rx)), []).append(lid)
        for members in pairs.values():
            lid = members[0]
            tx, rx = lid.split("->", 1)
            a, b = nodes.get(tx), nodes.get(rx)
            if a is None or b is None:
                continue
            d0 = float(np.hypot(a.x - b.x, a.y - b.y))
            if d0 < 0.5:
                continue
            d1 = np.hypot(px - a.x, py - a.y)
            d2 = np.hypot(px - b.x, py - b.y)
            excess = d1 + d2 - d0
            # expected link response to a body at p: shadowing inside the first Fresnel zones
            # + weaker scattering response that decays with excess path and bistatic range
            shadow = np.exp(-excess / self.lambda_w)
            scatter = np.clip(d0 / (d1 * d2 + 1e-6), 0, 1.5) * np.exp(-excess / self.lambda_s)
            rows.append(shadow + self.beta * scatter)
            ids.append(lid)
            groups.append(sorted(members))
        self.link_ids = ids            # one representative per physical path
        self.groups = groups           # all directional link ids measuring that path
        self.W = np.vstack(rows) if rows else None
        self.Fn = self.W / (np.linalg.norm(self.W, axis=0, keepdims=True) + 1e-9) if rows else None

    def can_localize(self) -> bool:
        if self.W is None or len(self.link_ids) < 3:
            return False
        txs = {l.split("->")[0] for l in self.link_ids}
        rxs = {l.split("->")[1] for l in self.link_ids}
        # all links sharing one endpoint -> star topology, no crossing ellipses
        return len(txs) >= 2 or len(rxs) >= 3 and len(txs) >= 1 and len(self.link_ids) >= 4

    # ------------------------------------------------------------ fusion
    def fuse(self, states: Dict[str, "object"], calibrated: bool) -> FusionResult:
        z = {lid: s.z for lid, s in states.items() if not s.stale}
        active = [lid for lid, s in states.items() if s.active and not s.stale]
        pos_z = np.array([max(0.0, v) for v in z.values()]) if z else np.zeros(0)
        intensity = float(np.clip(pos_z, 0, 20).mean()) if len(pos_z) else 0.0
        loc = self.can_localize()
        zone_act: Dict[str, float] = {r.id: 0.0 for r in self.fp.rooms}

        if not loc:
            # presence-only: global detection needs persistence handled upstream
            return FusionResult(None, [], [], active, len(active) > 0, intensity, zone_act, False)

        def path_z(members: List[str]) -> float:
            vals = [z[m] for m in members if m in z]
            return float(np.mean(vals)) if vals else 0.0

        s = np.log1p(np.array([max(0.0, path_z(g) - 2.5) for g in self.groups]))
        W, Fn = self.W, self.Fn
        detections: List[Detection] = []
        norm_s = float(np.linalg.norm(s))
        # Matched filter: cosine similarity between observed link-score vector and the expected
        # response of a body in each cell. Uses negative evidence (quiet links) too.
        corr0 = (s @ Fn) / (norm_s + 1e-9) if norm_s > 0 else np.zeros(Fn.shape[1])
        energy = 1 - np.exp(-norm_s / 2.0)
        img = (np.clip(corr0, 0, 1) ** 4 * energy).reshape(self.ny, self.nx)
        self.heat_acc = self.heat_acc * 0.995 + img * 0.005
        # Matching pursuit (CLEAN): pick best cell, explain its share of link scores, repeat.
        resid = s.copy()
        # thresholds (amplitude, cosine) for the first and for additional targets: extra targets
        # must be clearly explained by a distinct link subset to avoid ghost detections
        A1, C1, A2, C2 = 1.0, 0.55, 2.5, 0.7
        for it in range(self.max_targets):
            nr = float(np.linalg.norm(resid))
            if nr < 1.2:
                break
            proj = resid @ Fn                    # amplitude of each candidate
            c = int(np.argmax(proj))
            alpha = float(proj[c])
            cos = alpha / nr
            if alpha < (A1 if it == 0 else A2) or cos < (C1 if it == 0 else C2):
                break
            # uncertainty: cells whose projection is within 85% of the best
            good = proj >= 0.85 * alpha
            wts = (proj[good] - 0.85 * alpha) + 1e-6
            gx, gy = self.gx.ravel()[good], self.gy.ravel()[good]
            mx, my = float(np.average(gx, weights=wts)), float(np.average(gy, weights=wts))
            cx, cy = float(self.gx.ravel()[c]), float(self.gy.ravel()[c])
            mx, my = 0.5 * (mx + cx), 0.5 * (my + cy)
            cxx = float(np.average((gx - mx) ** 2, weights=wts))
            cyy = float(np.average((gy - my) ** 2, weights=wts))
            cxy = float(np.average((gx - mx) * (gy - my), weights=wts))
            cov = np.array([[cxx, cxy], [cxy, cyy]]) + np.eye(2) * 0.35 ** 2
            col = Fn[:, c]
            supp_paths = [k for k in range(len(self.groups)) if resid[k] > 0.3 and col[k] > 0.35 * col.max()]
            supp_links = [m for k in supp_paths for m in self.groups[k] if m in states]
            resid = np.clip(resid - alpha * col, 0, None)
            if len(supp_paths) < self.min_support:
                continue
            zs = [states[l].z for l in supp_links]
            dop = [states[l].speed_rel for l in supp_links if states[l].has_csi]
            conf = float(cos * (1 - np.exp(-alpha / 2.0)) * min(1.0, len(supp_paths) / 4.0) * (1.0 if calibrated else 0.7))
            detections.append(Detection(mx, my, cov, alpha, len(supp_paths), conf, supp_links,
                                        float(np.median(dop)) if dop else 0.0, float(np.mean(zs))))
        peak_max = float(img.max())

        # isolated activations: active links not supporting any detection
        used = {l for d in detections for l in d.links}
        active_paths = {frozenset(l.split("->", 1)) for l in active}
        transients = [l for l in active if l not in used and len(active_paths) < self.min_support + 1]

        flat = img.ravel()
        tot = flat.sum() + 1e-9
        for zid, mask in self.zone_masks.items():
            zone_act[zid] = float(flat[mask].sum() / tot) if peak_max > 0.05 else 0.0
        return FusionResult(img, detections, transients, active, len(detections) > 0, intensity, zone_act, True)
