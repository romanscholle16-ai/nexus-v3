"""Safety invariants: no live-trading capability, risk ceilings enforced even against a hand-edited
database, additive schema migration that never loses data."""
import json, pathlib, re
from nexus.core import db
from nexus.core.db import session, Setting, get_settings, clamp_risk, RISK_CEILINGS

ROOT = pathlib.Path(__file__).resolve().parents[1] / "nexus"


def test_live_trading_constant_and_no_order_code():
    from nexus.core import config
    assert config.LIVE_TRADING_ENABLED is False
    src = {p: p.read_text(encoding="utf-8") for p in ROOT.rglob("*.py")}
    banned = [r"requests\.(post|put|delete|patch)\(", r"\bhmac\b", r"api[_-]?secret", r"place_?order", r"create_?order",
              r"/api/v\d+/(order|trade)", r"X-MBX-APIKEY", r"OK-ACCESS-KEY", r"ccxt"]
    hits = [(str(p.relative_to(ROOT)), b) for p, t in src.items() for b in banned if re.search(b, t, re.I)]
    assert hits == [], f"order-placement / credential code found: {hits}"
    assert "LIVE_TRADING_ENABLED = False" in (ROOT / "core" / "config.py").read_text()
    assert 'os.environ' not in [l for l in (ROOT / "core" / "config.py").read_text().splitlines() if "LIVE_TRADING" in l][0]


def test_per_trade_risk_is_half_percent_everywhere():
    from nexus.backtest.engine import BTConfig
    st = get_settings()["risk"]
    assert st["max_trade_risk"] == 0.005 and BTConfig().risk_per_trade == 0.005
    assert st["max_instrument_risk"] == 0.005          # one position per instrument -> same as per-trade
    assert st["max_open_risk"] == 0.015 and st["max_cluster_risk"] == 0.01


def test_hand_edited_risk_row_is_clamped():
    with session() as s:
        row = s.get(Setting, "risk")
        bad = {"max_trade_risk": 0.05, "max_open_risk": "lots", "max_daily_loss": -1, "max_drawdown_suspend": 0.5,
               "correlation_threshold": 0.95, "max_positions": 50}
        if row is None:
            s.add(Setting(key="risk", value=json.dumps(bad)))
        else:
            row.value = json.dumps(bad)
    r = get_settings()["risk"]
    for k, cap in RISK_CEILINGS.items():
        assert 0 < r[k] <= cap, k
    assert r["max_trade_risk"] == 0.005 and r["max_positions"] == 3 and r["correlation_threshold"] == 0.7
    with session() as s:
        s.delete(s.get(Setting, "risk"))


def test_tightened_risk_kept():
    assert clamp_risk({**RISK_CEILINGS, "max_trade_risk": 0.0025})["max_trade_risk"] == 0.0025


def test_additive_migration_adds_missing_column_without_data_loss(tmp_path):
    from sqlalchemy import create_engine, text
    url = f"sqlite:///{tmp_path}/old.db"
    eng = create_engine(url)
    db.Base.metadata.create_all(eng)
    with eng.begin() as c:   # simulate an older database: drop a column by rebuilding the table
        c.execute(text("CREATE TABLE sh_old AS SELECT host, ok_count, fail_count, consecutive_failures, last_ok, "
                       "last_failure, last_error FROM source_health"))
        c.execute(text("DROP TABLE source_health")); c.execute(text("ALTER TABLE sh_old RENAME TO source_health"))
        c.execute(text("INSERT INTO source_health (host, ok_count, fail_count, consecutive_failures, last_error) "
                       "VALUES ('keep.me', 7, 0, 0, '')"))
    added = db._migrate(eng)
    assert "source_health.last_latency_ms" in added
    with eng.connect() as c:
        assert c.execute(text("SELECT ok_count FROM source_health WHERE host='keep.me'")).scalar() == 7
    assert db._migrate(eng) == []          # idempotent
