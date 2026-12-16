"""DEMO ONLY: generate N days of plausible *simulated* history so that the
Analytics section is meaningful right after the first start. All rows are
written with source='demo' and are never mixed with live data."""
from __future__ import annotations

import logging
import math
import time
from typing import List, Tuple

import numpy as np

from .domain import FloorPlan
from .storage import Storage

log = logging.getLogger("wmi.backfill")

# expected number of people present, by hour (weekday, weekend)
OCC_WD = [0.3, 0.2, 0.15, 0.1, 0.1, 0.2, 0.6, 1.6, 1.4, 0.7, 0.5, 0.5, 0.8, 0.8, 0.5, 0.5, 0.6, 0.9, 1.5, 2.0, 2.2, 1.8, 1.2, 0.6]
OCC_WE = [0.5, 0.3, 0.2, 0.1, 0.1, 0.1, 0.2, 0.4, 0.9, 1.4, 1.6, 1.7, 1.9, 1.8, 1.4, 1.3, 1.4, 1.6, 1.9, 2.2, 2.3, 2.0, 1.5, 0.9]
ZONE_PREF = {
    range(0, 7): ["camera", "camera", "disimpegno"],
    range(7, 10): ["cucina", "cucina", "ingresso", "soggiorno"],
    range(10, 18): ["ufficio", "ufficio", "cucina", "soggiorno"],
    range(18, 24): ["soggiorno", "soggiorno", "cucina", "camera"],
}


def _pref(hour: int) -> List[str]:
    for r, z in ZONE_PREF.items():
        if hour in r:
            return z
    return ["soggiorno"]


def backfill(st: Storage, fp: FloorPlan, days: int, seed: int = 3) -> None:
    if days <= 0:
        return
    have = st.query("SELECT MIN(ts) FROM metrics WHERE source='demo'")[0][0]
    if have is not None and have < time.time() - (days - 1) * 86400:
        return
    st.clear_source("demo")  # (re)generate a coherent simulated history
    t_start = time.time()
    rng = np.random.default_rng(seed)
    end = math.floor(time.time() / 60) * 60 - 120
    begin = end - days * 86400
    rooms = {r.id: r for r in fp.rooms}
    tps: List[Tuple] = []
    evs: List[Tuple] = []
    tid = 0
    occupancy = np.zeros(int((end - begin) // 60) + 1)

    t = float(begin)
    while t < end:
        lt = time.localtime(t)
        occ = (OCC_WE if lt.tm_wday >= 5 else OCC_WD)[lt.tm_hour]
        mean_dur = 600.0
        rate = occ / mean_dur          # arrivals per second keeping E[present] ≈ occ
        t += float(rng.exponential(1.0 / max(rate, 1e-5)))
        if t >= end:
            break
        dur = float(np.clip(rng.exponential(mean_dur), 30, 3600))
        tid += 1
        track = f"T-H{tid:05d}"
        zone_list = _pref(time.localtime(t).tm_hour)
        room = rooms.get(zone_list[int(rng.integers(len(zone_list)))], fp.rooms[0])
        pos = np.array([room.x + room.w / 2, room.y + room.h / 2])
        target = pos.copy()
        pause = 0.0
        prev_zone = None
        conf = float(rng.uniform(0.55, 0.9))
        evs.append((t, "track_new", "info", room.id, track, conf, f"Nuova traccia {track} in {room.name}", "demo"))
        k = 0
        while k < dur and t + k < end:
            if pause > 0:
                pause -= 1
                sp = 0.0
            else:
                d = target - pos
                dist = float(np.hypot(*d))
                if dist < 0.3:
                    if rng.random() < 0.25:
                        zl = _pref(time.localtime(t + k).tm_hour)
                        room = rooms.get(zl[int(rng.integers(len(zl)))], room)
                    target = np.array([rng.uniform(room.x + 0.4, room.x + room.w - 0.4), rng.uniform(room.y + 0.4, room.y + room.h - 0.4)])
                    pause = float(rng.exponential(25))
                    sp = 0.0
                else:
                    sp = float(rng.uniform(0.7, 1.2))
                    pos = pos + d / dist * min(sp, dist)
            jitter = rng.normal(0, 0.25, 2)
            x, y = float(np.clip(pos[0] + jitter[0], 0, fp.width)), float(np.clip(pos[1] + jitter[1], 0, fp.height))
            z = fp.zone_of(x, y)
            tps.append((t + k, "demo", track, round(x, 2), round(y, 2), z, round(sp, 2), round(conf, 3)))
            if z != prev_zone and prev_zone is not None and z is not None:
                evs.append((t + k, "zone_enter", "info", z, track, conf, f"{track}: {fp.room_name(prev_zone)} → {fp.room_name(z)}", "demo"))
            prev_zone = z or prev_zone
            k += 1
        occupancy[int((t - begin) // 60): int((t + k - begin) // 60) + 1] += 1
        evs.append((t + k, "track_lost", "info", prev_zone, track, None, f"Traccia {track} terminata (permanenza {k:.0f} s)", "demo"))

    # anomalies / transients / node events (Poisson)
    for typ, per_h, sev, msg in (("anomaly", 2.5, "warning", "Attivazione isolata su un link scartata (probabile interferenza)"),
                                 ("transient", 1.5, "info", "Variazione occasionale non confermata"),
                                 ("node", 0.05, "warning", "Nodo ESP-0{n} offline: copertura ridotta")):
        n = rng.poisson(per_h * days * 24)
        for ts in rng.uniform(begin, end, n):
            evs.append((float(ts), typ, sev, None, None, None, msg.replace("{n}", str(int(rng.integers(1, 8)))), "demo"))

    # minute metrics
    mets = []
    for i, occ in enumerate(occupancy):
        ts = begin + i * 60
        inten = float(occ * rng.uniform(1.5, 4.0) + rng.normal(0.3, 0.1)) if occ else float(abs(rng.normal(0.25, 0.08)))
        mets.append((ts, "demo", int(occ), round(inten, 3), round(float(occ * rng.uniform(0.5, 2.5)), 2),
                     round(float(np.clip(rng.normal(93, 3), 70, 100)), 1), 28, 8))
    st.insert_track_points(tps)
    st.insert_events_bulk(sorted(evs))
    st.insert_metrics(mets)
    log.info("Backfill demo: %d giorni, %d punti traccia, %d eventi (%.1fs)", days, len(tps), len(evs), time.time() - t_start)
