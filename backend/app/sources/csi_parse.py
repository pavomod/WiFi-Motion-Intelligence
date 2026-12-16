"""Parsers for CSI packets produced by real hardware.

Supported inputs
* ESP-IDF ``esp-csi`` / ESP32-CSI-Tool text lines::

      CSI_DATA,<seq>,<mac>,<rssi>,<rate>,...,<len>,<first_word>,"[i0 r0 i1 r1 ...]"

  (raw int8 buffer: imaginary/real pairs per subcarrier, 64 subcarriers for HT20 LLTF).
* JSON datagrams (recommended for custom firmware, see ``firmware/esp32_csi``)::

      {"node": "ESP-01", "tx": "AP-01", "ts": 1712345678.123, "rssi": -52,
       "csi": [i0, r0, i1, r1, ...]}            # or "amp": [...], "phase": [...]
"""
from __future__ import annotations

import json
import re
from typing import Dict, Optional

import numpy as np

from ..domain import N_SUBCARRIERS

_BRACKET = re.compile(r"\[([^\]]*)\]")


def raw_to_complex(buf) -> np.ndarray:
    """int8 [imag, real, imag, real, ...] -> complex vector of 52 data subcarriers."""
    a = np.asarray(buf, dtype=float)
    if a.size % 2:
        a = a[:-1]
    c = a[1::2] + 1j * a[0::2]
    return select_data_subcarriers(c)


def select_data_subcarriers(c: np.ndarray) -> np.ndarray:
    n = c.size
    if n == N_SUBCARRIERS:
        return c
    if n == 64:
        # ESP32 order: subcarriers 0..31 then -32..-1  -> shift to -32..31, keep -26..-1, 1..26
        s = np.fft.fftshift(c)
        return np.concatenate([s[6:32], s[33:59]])
    if n == 128 or n == 192:
        # HT-LTF / STBC variants: take the first 64-subcarrier block
        return select_data_subcarriers(c[:64])
    if n < 8:
        raise ValueError(f"buffer CSI troppo corto ({n} sottoportanti)")
    # unknown layout: resample magnitude/phase onto 52 bins
    x = np.linspace(0, 1, n)
    xi = np.linspace(0, 1, N_SUBCARRIERS)
    return np.interp(xi, x, np.abs(c)) * np.exp(1j * np.interp(xi, x, np.unwrap(np.angle(c))))


def parse_csi_line(line: str) -> Optional[Dict]:
    """Parse one esp-csi text line. Returns dict(tx_mac, rssi, csi) or None."""
    line = line.strip()
    if not line.startswith("CSI_DATA"):
        return None
    m = _BRACKET.search(line)
    if not m:
        return None
    head = line[: m.start()].rstrip(',"').split(",")
    vals = [int(v) for v in re.split(r"[\s,]+", m.group(1).strip()) if v]
    try:
        rssi = float(head[3])
    except (IndexError, ValueError):
        rssi = float("nan")
    mac = head[2] if len(head) > 2 else "unknown"
    return {"tx": mac.lower(), "rssi": rssi, "csi": raw_to_complex(vals)}


def parse_json_packet(data: Dict) -> Dict:
    if "csi" in data:
        csi = raw_to_complex(data["csi"])
    elif "amp" in data:
        amp = np.asarray(data["amp"], dtype=float)
        ph = np.asarray(data.get("phase", np.zeros_like(amp)), dtype=float)
        csi = select_data_subcarriers(amp * np.exp(1j * ph))
    else:
        csi = None
    return {
        "node": data.get("node") or data.get("rx"),
        "tx": str(data.get("tx") or "AP"),
        "mac": str(data["mac"]).lower() if data.get("mac") else None,   # receiver's own MAC (firmware >= 1.1)
        "ts": data.get("ts"),
        "rssi": float(data.get("rssi", np.nan)),
        "csi": csi,
    }


def parse_datagram(payload: bytes) -> Optional[Dict]:
    text = payload.decode("utf-8", errors="ignore").strip()
    if not text:
        return None
    if text.startswith("{"):
        return parse_json_packet(json.loads(text))
    return parse_csi_line(text)
