"""ESP32 mesh emulator: test LIVE mode (Config B) without hardware.

Sends UDP packets in exactly the format of firmware/esp32_csi (JSON, int8 CSI, node MAC,
transmitter MAC) to the backend, with channel physics from the project simulator
(1 router + 7 ESP32, apartment 14 x 9 m with walls, people walking between rooms).

Usage (from the project root, backend virtualenv):
    backend\\.venv\\Scripts\\python tools\\esp32_emulator.py --minutes 10 --empty 60

Then in the dashboard: LIVE + CFG B -> "Rete di sensing" -> "Ricerca dispositivi",
register the nodes with the coordinates printed at start-up, paste the floor plan
written to tools/emulator_floorplan.json, calibrate while the room is still empty.

--truth FILE writes the true (simulated) positions every 0.5 s, to compare with /api/tracks.
The data received by the backend is labelled "live" because it arrives on the live
UDP port: use the emulator only for testing, and delete live data afterwards if needed.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
from app.sources.simulator import Simulator  # noqa: E402


def to_int8(c52: np.ndarray) -> list:
    """52 data subcarriers -> 64-bin ESP32 layout, interleaved [imag, real] int8 (as esp_wifi CSI)."""
    s = np.zeros(64, complex)
    s[6:32], s[33:59] = c52[:26], c52[26:]
    c64 = np.fft.ifftshift(s)
    c64 = c64 / (np.abs(c64).max() + 1e-9) * 45          # AGC-like scaling into int8 range
    out = np.empty(128, np.int8)
    out[0::2] = np.clip(np.round(c64.imag), -127, 127)
    out[1::2] = np.clip(np.round(c64.real), -127, 127)
    return out.tolist()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1", help="backend address (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=5500, help="backend UDP port (default 5500)")
    ap.add_argument("--minutes", type=float, default=10, help="run time in minutes (default 10)")
    ap.add_argument("--empty", type=float, default=60, help="seconds of empty room at start, for calibration (default 60)")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--truth", default=None, help="optional JSON file for the true simulated positions")
    a = ap.parse_args()

    sim = Simulator("B", seed=a.seed)
    sim._empty_room_until = time.time() + a.empty
    sim.start()
    nodes = sim.nodes()
    mac = {n.id: "24:6f:28:00:00:%02x" % i for i, n in enumerate(nodes, 1)}
    roles = {n.id: n.role for n in nodes}

    fp_path = Path(__file__).with_name("emulator_floorplan.json")
    fp_path.write_text(json.dumps(sim.floorplan().to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
    print("Nodi emulati (registrarli con queste coordinate, ruolo TX+RX per gli ESP32):")
    for n in nodes:
        print(f"  {n.id:8s} {n.kind:7s} ruolo={n.role:5s} x={n.x:5.1f} y={n.y:5.1f} z={n.z:3.1f}  mac={mac[n.id]}")
    print(f"Planimetria: {fp_path}")
    print(f"Stanza vuota per {a.empty:.0f} s (calibrare ora), poi entrano le persone. Durata {a.minutes:g} min. Ctrl+C per fermare.")

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rng = np.random.default_rng(3)
    sent, t_end, last_truth = 0, time.time() + a.minutes * 60, 0.0
    try:
        while time.time() < t_end:
            for lf in sim.read():
                pairs = [(lf.tx, lf.rx)]
                if roles.get(lf.tx) == "txrx" and roles.get(lf.rx) == "txrx":
                    pairs.append((lf.rx, lf.tx))         # both nodes measure the reciprocal link
                for i in range(len(lf.t)):
                    if lf.csi is None or not np.all(np.isfinite(lf.csi[i])):
                        continue
                    for tx, rx in pairs:
                        pkt = {"node": rx, "mac": mac[rx], "tx": mac[tx], "ts": float(lf.t[i]),
                               "rssi": int(round(lf.rssi[i] + rng.normal(0, 0.5))), "csi": to_int8(lf.csi[i])}
                        sock.sendto(json.dumps(pkt, separators=(",", ":")).encode(), (a.host, a.port))
                        sent += 1
            if a.truth and time.time() - last_truth > 0.5:
                last_truth = time.time()
                gt = [{"id": g.id, "x": round(g.x, 2), "y": round(g.y, 2), "activity": g.activity} for g in sim.ground_truth()]
                tmp = a.truth + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"t": last_truth, "truth": gt, "sent": sent}, f)
                try:
                    os.replace(tmp, a.truth)
                except PermissionError:                  # reader has the file open (Windows): skip this update
                    pass
            time.sleep(0.02)
    except KeyboardInterrupt:
        pass
    print(f"Pacchetti inviati: {sent}")


if __name__ == "__main__":
    main()
