import os
import tempfile

os.environ["WMI_DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["WMI_DEMO_HISTORY_DAYS"] = "1"

import time  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def test_api_smoke():
    with TestClient(app) as c:
        assert c.get("/api/health").json()["status"] == "ok"
        sysinfo = c.get("/api/system").json()
        assert sysinfo["mode"] == "demo" and sysinfo["simulated"] is True
        time.sleep(1.5)
        snap = c.get("/api/snapshot").json()
        assert snap["source"] == "demo" and "kpi" in snap
        assert len(c.get("/api/nodes").json()) >= 8
        assert c.get("/api/analytics/hourly?hours=24").status_code == 200
        assert c.get("/api/analytics/spatial?hours=24").json()["nx"] > 0
        r = c.get("/api/export?kind=events&format=csv&hours=24")
        assert r.status_code == 200 and r.text.startswith("id,ts,type")
        j = c.get("/api/export?kind=metrics&format=json&hours=24").json()
        assert j["simulated"] is True and j["source"] == "demo"
        assert c.post("/api/system/mode", json={"mode": "analysis", "config": "B"}).json()["mode"] == "analysis"
        assert c.post("/api/calibration/start", json={"duration_s": 5}).status_code == 409
        assert c.post("/api/system/mode", json={"mode": "demo", "config": "A"}).json()["capabilities"]["localization"] is False
        with c.websocket_connect("/ws/live") as ws:
            assert ws.receive_json()["type"] == "hello"
