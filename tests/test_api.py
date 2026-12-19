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


def test_new_endpoints_respond():
    for path in ("/api/system", "/api/agents", "/api/data/health", "/api/regimes", "/api/risk", "/api/specs/admin"):
        r = c.get(path); assert r.status_code == 200, (path, r.text)
    assert c.get("/api/risk").json()["live_trading_enabled"] is False
    names = {x["name"] for x in c.get("/api/agents").json()["services"]}
    assert {"research_coordinator", "data_quality", "independent_verification", "health"} <= names


def test_risk_settings_cannot_be_loosened():
    r = c.put("/api/settings/risk", json={"max_trade_risk": 0.02})
    assert r.status_code == 400
    r = c.put("/api/settings/risk", json={"max_drawdown_suspend": 0.5})
    assert r.status_code == 400
    r = c.put("/api/settings/risk", json={"max_trade_risk": 0.004})     # tightening is allowed
    assert r.status_code == 200 and r.json()["risk"]["max_trade_risk"] == 0.004
    assert r.json()["risk"]["max_open_risk"] == 0.015                   # other keys preserved
    c.put("/api/settings/risk", json={"max_trade_risk": 0.005})


def test_spec_verification_requires_official_source():
    r = c.post("/api/specs/BTCUSDT/verify", json={"updates": {"taker_fee": {"value": 0.0006, "source_url": "https://example.com", "quote": "taker 0.06%"}}})
    assert r.status_code == 400
    r = c.post("/api/specs/BTCUSDT/verify", json={"updates": {"taker_fee": {"value": 0.0006, "source_url": "https://www.btcc.com/en-CA/fees", "quote": ""}}})
    assert r.status_code == 400
    r = c.post("/api/specs/NOPE/verify", json={"updates": {}})
    assert r.status_code == 404


def test_spec_verification_appends_version():
    from nexus.specs.specs import get_spec
    v0 = get_spec("ETHUSDT").version
    r = c.post("/api/specs/ETHUSDT/verify", json={"updates": {"tick_size": {"value": get_spec("ETHUSDT").tick_size,
               "source_url": "https://www.btcc.com/en-CA/test-fixture", "quote": "test fixture quote"}}, "verified_by": "pytest"})
    assert r.status_code == 200 and r.json()["new_version"] == v0 + 1
    assert r.json()["verification"]["fields"]["tick_size"] == "VERIFIED"
    assert get_spec("ETHUSDT", v0).version == v0                       # old version still retrievable


def test_resume_requires_typed_confirmation():
    r = c.post("/api/paper/crypto/resume", json={"confirm": "yes", "note": "x"})
    assert r.status_code == 400
