"""Per-link processing: buffering, CSI cleaning, anomaly (motion) detection and
feature extraction.

Pipeline per link, every engine tick:
    raw CSI ─► phase sanitisation ─► amplitude normalisation (AGC)
            ─► Hampel outlier removal ─► Butterworth low-pass
            ─► PCA motion statistic + Doppler profile
            ─► robust z-score vs. empty-room baseline ─► motion probability
RSSI-only links (Config A) use the variance and mean shift of RSSI instead.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, List, Optional, Tuple

import numpy as np

from ..domain import LinkFrames
from . import dsp


@dataclass
class LinkState:
    link_id: str
    tx: str
    rx: str
    has_csi: bool
    stat: float = 0.0
    z: float = 0.0
    p: float = 0.0
    active: bool = False
    pkt_rate: float = 0.0
    rssi_mean: Optional[float] = None
    rssi_std: float = 0.0
    doppler_hz: float = 0.0
    speed_rel: float = 0.0
    snr_db: Optional[float] = None
    pc_ratio: float = 0.0
    calibrated: bool = False
    last_t: float = 0.0
    stale: bool = False

    def to_dict(self) -> dict:
        d = self.__dict__.copy()
        for k, v in d.items():
            if isinstance(v, float):
                d[k] = round(v, 4)
        return d


class _Baseline:
    """Empty-room statistic baseline (median, robust sigma) with uncalibrated fallback."""

    def __init__(self, floor: float):
        self.floor = floor
        self.value: Optional[Tuple[float, float]] = None
        self.hist: Deque[Tuple[float, float]] = deque(maxlen=3000)
        self._calib: List[float] = []
        self.last = 0.0

    def begin(self) -> None:
        self._calib = []

    def end(self) -> bool:
        if len(self._calib) < 5:
            return False
        med, sig = dsp.robust_stats(np.array(self._calib))
        self.value = (med, max(sig, 0.08 * med, self.floor))
        return True

    def current(self, now: float) -> Tuple[float, float]:
        if self.value is not None:
            return self.value
        # Uncalibrated fallback: low quantile of the last 60 s (assumes some quiet moments).
        h = np.array([s for (t, s) in self.hist if t >= now - 60])
        if len(h) < 10:
            return 0.0, 1e9  # not enough data: never trigger
        q = float(np.quantile(h, 0.1))
        _, sig = dsp.robust_stats(h[h <= np.quantile(h, 0.3)])
        return q, max(sig, 0.1 * q, self.floor)

    def z(self, stat: float, now: float, calibrating: bool) -> float:
        self.last = stat
        self.hist.append((now, stat))
        if calibrating:
            self._calib.append(stat)
        med, sig = self.current(now)
        return (stat - med) / sig

    def adapt(self, rate: float) -> None:
        if self.value is not None:
            med, sig = self.value
            self.value = ((1 - rate) * med + rate * self.last, sig)


class LinkProcessor:
    ENTER_Z = 4.0
    EXIT_Z = 2.5

    def __init__(self, link_id: str, tx: str, rx: str):
        self.link_id, self.tx, self.rx = link_id, tx, rx
        self.t = np.zeros(0)
        self.rssi = np.zeros(0)
        self.amp: Optional[np.ndarray] = None       # normalised amplitude (n, K)
        self.amp_raw: Optional[np.ndarray] = None   # |H| (n, K)
        self.phase: Optional[np.ndarray] = None     # sanitised phase (n, K)
        self.has_csi = False
        self.b_csi = _Baseline(floor=1e-4)
        self.b_rssi = _Baseline(floor=0.25)   # RSSI is quantised to 1 dB
        self.baseline_rssi: Optional[float] = None
        self.calibrated = False
        self._calib_rssi: List[float] = []
        self.state = LinkState(link_id, tx, rx, False)
        self._last_pc1 = np.zeros(0)

    # ------------------------------------------------------------ buffers
    @property
    def window_s(self) -> float:
        return 2.0 if self.has_csi else 8.0

    @property
    def keep_s(self) -> float:
        return 6.0 if self.has_csi else 30.0

    def push(self, fr: LinkFrames) -> None:
        if fr.has_csi:
            self.has_csi = True
            amp_raw = np.abs(fr.csi)
            amp = dsp.normalize_amplitude(fr.csi)
            ph = dsp.sanitize_phase(fr.csi)
            if self.amp is None or self.amp.shape[1] != amp.shape[1]:
                self.amp, self.amp_raw, self.phase = amp, amp_raw, ph
                self.t, self.rssi = fr.t.copy(), fr.rssi.astype(float).copy()
            else:
                self.amp = np.vstack([self.amp, amp])
                self.amp_raw = np.vstack([self.amp_raw, amp_raw])
                self.phase = np.vstack([self.phase, ph])
                self.t = np.concatenate([self.t, fr.t])
                self.rssi = np.concatenate([self.rssi, fr.rssi.astype(float)])
        else:
            self.t = np.concatenate([self.t, fr.t])
            self.rssi = np.concatenate([self.rssi, fr.rssi.astype(float)])
        # trim
        if len(self.t):
            keep = self.t >= self.t[-1] - self.keep_s
            if not keep.all():
                self.t, self.rssi = self.t[keep], self.rssi[keep]
                if self.amp is not None and self.has_csi and len(self.amp) == len(keep):
                    self.amp, self.amp_raw, self.phase = self.amp[keep], self.amp_raw[keep], self.phase[keep]

    def fs(self) -> float:
        if len(self.t) < 3:
            return 0.0
        dt = np.diff(self.t[-min(len(self.t), 200):])
        dt = dt[dt > 0]
        return float(1.0 / np.median(dt)) if len(dt) else 0.0

    # --------------------------------------------------------- calibration
    def begin_calibration(self) -> None:
        self.b_csi.begin()
        self.b_rssi.begin()
        self._calib_rssi = []

    def end_calibration(self) -> bool:
        ok_r = self.b_rssi.end()
        ok_c = self.b_csi.end() if self.has_csi else True
        if self._calib_rssi:
            self.baseline_rssi = float(np.median(self._calib_rssi))
        self.calibrated = ok_r and ok_c
        return self.calibrated

    # ---------------------------------------------------------- processing
    def process(self, now: float, calibrating: bool = False) -> LinkState:
        st = self.state
        st.has_csi = self.has_csi
        st.calibrated = self.calibrated
        if len(self.t) == 0:
            st.stale = True
            return st
        st.last_t = float(self.t[-1])
        st.stale = now - st.last_t > 2.5
        fs = self.fs()
        st.pkt_rate = fs
        w = self.t >= self.t[-1] - self.window_s
        if w.sum() < (12 if self.has_csi else 4):
            return st
        rssi_w = self.rssi[w]
        st.rssi_mean = float(np.mean(rssi_w))
        st.rssi_std = float(np.std(rssi_w))

        # RSSI term (pre-AGC power): fluctuation + mean shift vs. empty-room level (body shadowing)
        short = self.t >= self.t[-1] - 1.0
        shift = abs(float(np.mean(self.rssi[short])) - self.baseline_rssi) if self.baseline_rssi is not None else 0.0
        stat_r = st.rssi_std + 0.5 * shift
        z_r = self.b_rssi.z(stat_r, now, calibrating)

        if self.has_csi and self.amp is not None:
            # CSI term (post-AGC shape): coherent multi-subcarrier fluctuation captured by PCA
            x = dsp.hampel(self.amp[w], window=3)
            x = dsp.lowpass(x, fs, cutoff=min(10.0, fs / 3))
            stat_c, pc1, ratio = dsp.pca_motion(x)
            st.pc_ratio = ratio
            self._last_pc1 = pc1
            fd, fc = dsp.doppler_profile(pc1, fs)
            st.doppler_hz = fc
            st.speed_rel = dsp.speed_from_doppler(fc)
            st.snr_db = dsp.estimate_snr_db(self.amp_raw[w], fs)
            z_c = self.b_csi.z(stat_c, now, calibrating)
            st.stat = float(stat_c)
            st.z = float(max(z_c, 0.8 * z_r))
        else:
            st.doppler_hz = 0.0
            st.speed_rel = 0.0
            st.snr_db = None
            st.stat = float(stat_r)
            st.z = float(z_r)
        if calibrating:
            self._calib_rssi.append(st.rssi_mean)

        if st.active:
            st.active = st.z > self.EXIT_Z
        else:
            st.active = st.z > self.ENTER_Z
        st.p = float(1.0 / (1.0 + np.exp(-(st.z - 3.5) / 1.0)))
        if st.stale:
            st.p, st.active = 0.0, False
        return st

    def adapt_baseline(self, rate: float = 0.002) -> None:
        """Slow drift compensation, called only when the whole system sees no motion."""
        self.b_csi.adapt(rate)
        self.b_rssi.adapt(rate)

    # ------------------------------------------------------------- charts
    def chart_snapshot(self, seconds: float = 4.0, max_points: int = 120) -> Dict[str, object]:
        if len(self.t) == 0:
            return {}
        m = self.t >= self.t[-1] - seconds
        idx = np.nonzero(m)[0]
        step = max(1, len(idx) // max_points)
        idx = idx[::step]
        out: Dict[str, object] = {
            "link_id": self.link_id,
            "t": np.round(self.t[idx], 3).tolist(),
            "rssi": np.round(self.rssi[idx], 1).tolist(),
        }
        if self.has_csi and self.amp_raw is not None and len(self.amp_raw) == len(self.t):
            amp_db = 20 * np.log10(self.amp_raw[idx] + 1e-9)
            out["amp_mean_db"] = np.round(amp_db.mean(axis=1), 3).tolist()
            out["amp_var"] = np.round(self.amp[idx].std(axis=1), 4).tolist()
            out["phase_sc"] = np.round(self.phase[idx][:, 13], 4).tolist()
            out["phase_sc2"] = np.round(self.phase[idx][:, 38], 4).tolist()
            out["spectrum_db"] = np.round(20 * np.log10(self.amp_raw[-1] + 1e-9), 2).tolist()
            out["phase_profile"] = np.round(self.phase[-1], 3).tolist()
        return out
