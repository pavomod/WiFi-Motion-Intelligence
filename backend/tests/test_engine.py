"""Unit + integration tests for the sensing pipeline (run: pytest -q)."""
import math

import numpy as np
import pytest

from app.analysis import generate_sample, parse_dataset, run_analysis
from app.engine import dsp
from app.engine.fusion import Detection
from app.engine.tracking import MultiTargetTracker
from app.sources.csi_parse import parse_csi_line, raw_to_complex
from app.sources.simulator import Simulator
from app.engine.core import SensingEngine


def test_sanitize_phase_removes_linear_offset():
    k = np.arange(52)
    true = 0.3 * np.sin(k / 6)
    csi = np.exp(1j * (true + 1.7 + 0.25 * k))[None, :]   # CFO + STO
    ph = dsp.sanitize_phase(csi)[0]
    assert np.allclose(ph - ph.mean(), true - true.mean() - np.polyval(np.polyfit(k, true, 1), k) + np.polyval(np.polyfit(k, true, 1), k).mean(), atol=1e-6)


def test_hampel_removes_spike():
    x = np.sin(np.linspace(0, 3, 100))[:, None].repeat(4, axis=1)
    x[50, 2] += 10
    y = dsp.hampel(x, window=3)
    assert abs(y[50, 2] - x[49, 2]) < 0.2


def test_pca_motion_detects_coherent_fluctuation():
    rng = np.random.default_rng(0)
    quiet = 1 + 0.01 * rng.standard_normal((100, 52))
    moving = quiet + 0.2 * np.sin(np.linspace(0, 20, 100))[:, None] * np.cos(np.arange(52) / 4)[None, :]
    assert dsp.pca_motion(moving)[0] > 5 * dsp.pca_motion(quiet)[0]


def test_doppler_speed_estimate():
    fs = 50.0
    t = np.arange(128) / fs
    f, fc = dsp.doppler_profile(np.sin(2 * np.pi * 8 * t), fs)
    assert abs(f - 8) < 0.5


def test_tracker_confirms_and_follows_target():
    tr = MultiTargetTracker()
    cov = np.eye(2) * 0.1
    confirmed = []
    for i in range(20):
        new, _, _ = tr.step(i * 0.2, [Detection(1 + 0.2 * i, 2.0, cov, 3.0, 3, 0.8)])
        confirmed += new
    assert len(confirmed) == 1
    t = tr.confirmed()[0]
    assert abs(t.x[0] - (1 + 0.2 * 19)) < 0.3
    assert 0.6 < t.speed < 1.4          # 0.2 m per 0.2 s = 1 m/s
    assert t.id.startswith("T-")


def test_tracker_rejects_single_blip():
    tr = MultiTargetTracker()
    tr.step(0.0, [Detection(5, 5, np.eye(2) * 0.1, 2, 2, 0.5)])
    for i in range(1, 6):
        tr.step(i * 0.2, [])
    assert not tr.confirmed()


def test_esp_csi_line_parser():
    vals = " ".join(str(v) for v in [3, 4] * 64)
    p = parse_csi_line(f'CSI_DATA,1,aa:bb:cc:dd:ee:ff,-55,11,1,0,0,0,0,0,0,0,0,0,0,0,0,0,128,0,"[{vals}]"')
    assert p["rssi"] == -55 and p["csi"].shape == (52,)
    assert np.allclose(np.abs(p["csi"]), 5)


def test_raw_to_complex_layouts():
    assert raw_to_complex([1, 2] * 52).shape == (52,)
    assert raw_to_complex([1, 2] * 64).shape == (52,)


def _virtual_engine(seconds, config="B", people=1, seed=3):
    clk = {"t": 1_700_000_000.0}
    sim = Simulator(config, seed=seed, max_people=people, clock=lambda: clk["t"])
    sim.start()
    eng = SensingEngine(sim, None, persist=False, clock=lambda: clk["t"])
    snaps = []
    for _ in range(int(seconds / 0.2)):
        clk["t"] += 0.2
        snaps.append(eng.step())
    return sim, eng, snaps


def test_end_to_end_demo_localization_error_is_bounded():
    sim, eng, snaps = _virtual_engine(90, people=1)
    assert all(p.calibrated for p in eng.procs.values())
    assert eng.loc_errors, "no confirmed tracks were produced"
    assert float(np.median(eng.loc_errors)) < 1.8
    assert any(e.type == "track_new" for e in eng.recent_events)


def test_config_a_never_claims_localization():
    sim, eng, snaps = _virtual_engine(40, config="A")
    assert all(not s["localization"] for s in snaps)
    assert all(not s["tracks"] for s in snaps)
    assert snaps[-1]["kpi"]["entity_count"] is None


def test_analysis_roundtrip_json():
    data, mime = generate_sample(seconds=20, fs=20.0, fmt="json")
    packets, nodes, fp = parse_dataset(data, "s.json")
    assert nodes and fp and len(packets) == 28
    res = run_analysis(data, "s.json", calibrate_first_s=5)
    assert res["summary"]["csi"] and res["summary"]["localization"]
    assert res["summary"]["duration_s"] > 15


def test_analysis_rejects_bad_csv():
    from app.analysis import DatasetError
    with pytest.raises(DatasetError):
        parse_dataset(b"foo,bar\n1,2\n", "x.csv")


# ---------------------------------------------------------------- walls / floor-plan inference
from app.domain import FloorPlan, Room, wall_crossings  # noqa: E402
from app.engine.fusion import SensorFusion  # noqa: E402
from app.engine.mapping import StaticLink, TrackPoint, estimate_floorplan  # noqa: E402


def test_walls_derived_with_door_gap():
    fp = FloorPlan("t", 4, 2, [Room("a", "A", 0, 0, 2, 2), Room("b", "B", 2, 0, 2, 2)], doors=[(2, 1, 0.8)])
    inner = [w for w in fp.walls if w[0] == w[2] == 2]
    assert sorted(inner) == [(2, 0, 2, 0.6), (2, 1.4, 2, 2)]
    W = np.array(fp.walls)
    assert wall_crossings(np.array([1, 0.3]), np.array([3, 0.3]), W) == 1     # through the wall
    assert wall_crossings(np.array([1, 1.0]), np.array([3, 1.0]), W) == 0     # through the door


def test_simulator_routes_through_doors():
    sim = Simulator("B", seed=3)
    path = sim._route(np.array([1.5, 0.8, 1.0]), np.array([12.0, 7.0, 1.0]))
    pts = [np.array([1.5, 0.8])] + [p[:2] for p in path] + [np.array([12.0, 7.0])]
    W = np.array(sim.fp.walls)
    assert all(wall_crossings(a, b, W) == 0 for a, b in zip(pts, pts[1:]))


def test_reciprocal_links_fused_as_one_path():
    fp = FloorPlan("t", 6, 6, [Room("a", "A", 0, 0, 6, 6)])
    from app.domain import Node
    nodes = {n: Node(n, n, "esp32", "txrx", x, y, 1.0) for n, x, y in [("A", 0.5, 0.5), ("B", 5.5, 0.5), ("C", 3.0, 5.5)]}
    f = SensorFusion(fp)
    f.update_geometry(nodes, ["A->B", "B->A", "A->C", "C->A", "B->C"])
    assert len(f.link_ids) == 3 and sorted(map(len, f.groups)) == [1, 2, 2]


def _synthetic_two_rooms(seed=0, n=6000, noise=0.45):
    """Walker in a 10x6 m flat split by a wall at x=5 with a 1 m door at y=2; noisy 1 Hz estimates."""
    rng = np.random.default_rng(seed)
    pos, tgt, path, pts, t, tid = np.array([2.0, 3.0]), None, [], [], 0.0, 0
    for _ in range(n):
        if not path:
            tgt = np.array([rng.uniform(0.6, 9.4), rng.uniform(0.6, 5.4)])
            path = ([np.array([4.6, 2.0]), np.array([5.4, 2.0])] if pos[0] < 5 else [np.array([5.4, 2.0]), np.array([4.6, 2.0])]) \
                if (pos[0] < 5) != (tgt[0] < 5) else []
            path.append(tgt)
        d = path[0] - pos
        step = min(1.0, np.linalg.norm(d))
        pos = pos + d / (np.linalg.norm(d) + 1e-9) * step
        if np.linalg.norm(path[0] - pos) < 0.05:
            path.pop(0)
        t += 1.0
        if rng.random() < 0.01:
            tid += 1
        est = pos + rng.normal(0, noise, 2)
        pts.append(TrackPoint(t, f"T-{tid}", float(est[0]), float(est[1]), 0.8))
    return pts


def test_floorplan_inference_finds_wall_and_door():
    pts = _synthetic_two_rooms()
    nodes = [(0.3, 0.3), (9.7, 0.3), (9.7, 5.7), (0.3, 5.7), (5.0, 0.3), (5.0, 5.7), (2.5, 3.0), (7.5, 3.0)]
    W = np.array([[5, 0, 5, 1.5], [5, 2.5, 5, 6]])
    links = []
    for i, a in enumerate(nodes):
        for b in nodes[i + 1:]:
            d = max(np.hypot(a[0] - b[0], a[1] - b[1]), 0.5)
            links.append(StaticLink(a, b, -40 - 20 * np.log10(d) - 5.0 * int(wall_crossings(np.array(a), np.array(b), W))))
    r = estimate_floorplan(pts, 10.0, 6.0, links)
    assert r["status"] == "ok"
    vertical = [w for w in r["walls"] if w["x1"] == w["x2"] and abs(w["x1"] - 5.0) <= 0.5]
    assert sum(w["y2"] - w["y1"] for w in vertical) >= 3.0
    assert any(abs(d["y"] - 2.0) <= 0.75 and abs(d["x"] - 5.0) <= 0.5 for d in r["doors"])
    assert len(r["rooms"]) == 2
    assert r["wall_loss_db"] is not None and 3.0 <= r["wall_loss_db"] <= 7.0
    assert r["reliable"]


def test_floorplan_inference_needs_data():
    r = estimate_floorplan([TrackPoint(i, "T-1", 1.0, 1.0, 0.5) for i in range(50)], 10, 6)
    assert r["status"] == "dati insufficienti" and not r["walls"]


def test_tracker_coasting_stays_inside_floorplan():
    tr = MultiTargetTracker(bounds=(5.0, 4.0))
    cov = np.eye(2) * 0.05
    for i in range(8):                                   # walking fast towards the top wall
        tr.step(i * 0.2, [Detection(2.5, 2.0 - 0.3 * i, cov, 3.0, 3, 0.8)])
    for i in range(8, 30):                               # then lost: coasting must not leave the plan
        tr.step(i * 0.2, [])
    for t in tr.tracks:
        assert 0.0 <= t.x[0] <= 5.0 and 0.0 <= t.x[1] <= 4.0
