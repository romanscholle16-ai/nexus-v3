from fastapi.testclient import TestClient
from nexus.api.app import app

c = TestClient(app)


def test_all_get_endpoints():
    for u in ["/api/overview", "/api/markets/crypto", "/api/markets/index", "/api/strategies", "/api/experiments",
              "/api/graveyard", "/api/lab", "/api/market-monitor", "/api/paper", "/api/health", "/api/specs",
              "/api/data/datasets", "/api/settings", "/api/audit", "/api/portfolio/combined"]:
        r = c.get(u)
        assert r.status_code == 200, u


def test_overview_has_no_fabricated_equity_without_history():
    o = c.get("/api/overview").json()
    assert o["starting_balance"] == 500 and o["live_trading_enabled"] is False
    assert o["performance"]["current_equity"] is None


def test_settings_roundtrip_and_validation():
    r = c.put("/api/settings/research", json={**c.get("/api/settings").json()["research"], "cycle_minutes": 90})
    assert r.status_code == 200 and r.json()["research"]["cycle_minutes"] == 90
    assert c.put("/api/settings/nonsense", json=1).status_code == 400


def test_pause_resume():
    assert c.post("/api/control/pause").json()["paused"] is True
    assert c.get("/api/settings").json()["system"]["paused"] is True
    assert c.post("/api/control/resume").json()["paused"] is False


def test_unknown_strategy_404():
    assert c.get("/api/strategies/999999").status_code == 404


def test_specs_report_unverified():
    v = c.get("/api/specs").json()["verification"]
    assert all(not x["fully_verified"] for x in v.values())
