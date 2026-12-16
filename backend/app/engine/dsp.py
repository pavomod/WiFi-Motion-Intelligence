"""Signal-processing primitives for CSI / RSSI (NumPy + SciPy).

All functions are pure and work on arrays shaped (time, subcarrier) unless
stated otherwise, so they can be reused by the live engine and by offline
analysis of recorded datasets.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Optional, Tuple

import numpy as np
from scipy import signal

from ..domain import N_SUBCARRIERS, WAVELENGTH_M

K_IDX = np.arange(N_SUBCARRIERS) - N_SUBCARRIERS // 2


def sanitize_phase(csi: np.ndarray) -> np.ndarray:
    """Remove CFO (common phase) and STO/SFO (linear slope across subcarriers).

    Classic linear-transform sanitisation: unwrap along frequency, then subtract
    the least-squares line  φ_k = a·k + b  fitted per packet.
    """
    ph = np.unwrap(np.angle(csi), axis=1)
    k = np.arange(ph.shape[1], dtype=float)
    k_c = k - k.mean()
    a = (ph * k_c[None, :]).sum(axis=1) / (k_c ** 2).sum()
    b = ph.mean(axis=1)
    return ph - a[:, None] * k_c[None, :] - b[:, None]


def normalize_amplitude(csi: np.ndarray) -> np.ndarray:
    """|H| divided by its per-packet mean: removes AGC gain jumps."""
    amp = np.abs(csi)
    return amp / (amp.mean(axis=1, keepdims=True) + 1e-12)


def hampel(x: np.ndarray, window: int = 5, n_sigma: float = 3.0) -> np.ndarray:
    """Hampel outlier filter along axis 0 (time). Replaces spikes with the local median."""
    if x.shape[0] < 2 * window + 1:
        return x
    from scipy.ndimage import median_filter

    size = (2 * window + 1,) + (1,) * (x.ndim - 1)
    med = median_filter(x, size=size, mode="nearest")
    # global (per-subcarrier) MAD of the residual: cheaper than a second rolling median
    mad = np.median(np.abs(x - med), axis=0, keepdims=True) * 1.4826
    out = x.copy()
    mask = np.abs(x - med) > n_sigma * (mad + 1e-12)
    out[mask] = med[mask]
    return out


def lowpass(x: np.ndarray, fs: float, cutoff: float = 8.0, order: int = 4) -> np.ndarray:
    """Zero-phase Butterworth low-pass along time. Skipped if fs too low or window too short."""
    if fs <= 2.5 * cutoff:
        return x
    sos = _butter(order, round(cutoff, 1), round(fs))
    padlen = 3 * (2 * len(sos) + 1)
    if x.shape[0] <= padlen:
        return x
    return signal.sosfiltfilt(sos, x, axis=0)


@lru_cache(maxsize=64)
def _butter(order: int, cutoff: float, fs: float) -> np.ndarray:
    return signal.butter(order, cutoff, btype="low", fs=fs, output="sos")


def pca_motion(x: np.ndarray, n_comp: int = 3) -> Tuple[float, np.ndarray, float]:
    """PCA on the (time × subcarrier) window.

    Body motion modulates many subcarriers coherently, so its energy collects in
    the first principal components while white noise spreads evenly.
    Returns (motion statistic, first PC time series, explained-variance ratio).
    """
    if x.shape[0] < 4:
        return 0.0, np.zeros(x.shape[0]), 0.0
    xc = x - x.mean(axis=0, keepdims=True)
    try:
        # eigen-decomposition of the K×K covariance (faster than SVD of the T×K window)
        evals, evecs = np.linalg.eigh(xc.T @ xc)
    except np.linalg.LinAlgError:
        return 0.0, np.zeros(x.shape[0]), 0.0
    evals = np.clip(evals[::-1], 0, None)
    energy = float(np.sqrt(np.sum(evals[:n_comp]) / x.shape[0]))
    ratio = float(np.sum(evals[:n_comp]) / (np.sum(evals) + 1e-12))
    pc1 = xc @ evecs[:, -1]
    return energy, pc1, ratio


def doppler_profile(pc: np.ndarray, fs: float, fmin: float = 0.4) -> Tuple[float, float]:
    """Dominant and centroid frequency of the PC1 fluctuation (Hz).

    For a reflector moving at radial speed v the path length changes at up to 2v,
    giving a Doppler-like fluctuation f ≈ 2v/λ  ->  v ≈ f·λ/2  (a *relative* speed:
    geometry-dependent, never an absolute velocity).
    """
    n = len(pc)
    if n < 16 or fs <= 2 * fmin:
        return 0.0, 0.0
    x = signal.detrend(pc) * np.hanning(n)
    spec = np.abs(np.fft.rfft(x)) ** 2
    f = np.fft.rfftfreq(n, 1.0 / fs)
    band = f >= fmin
    if not band.any() or spec[band].sum() <= 0:
        return 0.0, 0.0
    fd = float(f[band][np.argmax(spec[band])])
    fc = float(np.sum(f[band] * spec[band]) / spec[band].sum())
    return fd, fc


def speed_from_doppler(f_hz: float) -> float:
    return f_hz * WAVELENGTH_M / 2.0


def estimate_snr_db(amp: np.ndarray, fs: float) -> Optional[float]:
    """Rough SNR: signal power over high-frequency residual power."""
    if amp.shape[0] < 20:
        return None
    # white-noise variance from first differences (slow channel variations cancel out)
    p_noise = float(np.mean(np.diff(amp, axis=0) ** 2) / 2) + 1e-12
    p_sig = float(np.mean(amp ** 2))
    return float(10 * np.log10(p_sig / p_noise))


def robust_stats(x: np.ndarray) -> Tuple[float, float]:
    """Median and MAD (scaled to sigma)."""
    if len(x) == 0:
        return 0.0, 0.0
    med = float(np.median(x))
    mad = float(np.median(np.abs(x - med)) * 1.4826)
    return med, mad
