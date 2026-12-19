import pytest
from nexus.backtest.costs import CostModel
from nexus.risk.risk import size_position, limit_breaches

CM = CostModel(0.001, 0.0005, 10.0, 1.0)


def test_size_from_stop_distance(flat_spec):
    r = size_position(1000, 0.01, 100.0, 5.0, 1, flat_spec, CM, 10, 1.0)
    per_unit = 5 + 100 * (12e-4 + 0.002)        # 5.32
    assert r.qty == pytest.approx(int(10 / per_unit / 0.01) * 0.01)   # 1.87
    assert r.risk_amount == pytest.approx(r.qty * 5)
    assert r.margin == pytest.approx(r.qty * 100 / 10)


def test_rejects_when_min_qty_exceeds_budget(flat_spec):
    from dataclasses import replace
    r = size_position(500, 0.005, 60000, 3000, 1, replace(flat_spec, min_qty=0.001, qty_step=0.001), CM, 10, 0.5)
    assert not r.ok and "never increased" in r.reason


def test_open_risk_cap(flat_spec):
    r = size_position(1000, 0.01, 100, 5, 1, flat_spec, CM, 10, 1.0, open_risk=15, max_open_risk_frac=0.015)
    assert not r.ok and "open risk" in r.reason


def test_liquidation_inside_stop_rejected(flat_spec):
    r = size_position(1000, 0.01, 100, 15, 1, flat_spec, CM, 10, 1.0)   # liq at 91 > stop 85
    assert not r.ok and "liquidation" in r.reason


def test_limit_breaches():
    L = {"max_daily_loss": 0.02, "max_weekly_loss": 0.04, "max_drawdown_suspend": 0.08}
    assert limit_breaches(1000, 1000, 1000, 1000, L) == []
    assert len(limit_breaches(979, 1000, 1000, 1000, L)) == 1
    assert len(limit_breaches(919, 1000, 1000, 1000, L)) == 3


from nexus.risk.risk import portfolio_gate, risk_multiplier
LIM = {"max_open_risk": 0.015, "max_positions": 3, "max_positions_per_instrument": 1, "max_instrument_risk": 0.01,
       "correlation_threshold": 0.7, "max_cluster_risk": 0.01}


def test_portfolio_gate_rules():
    eq = 1000
    assert portfolio_gate([], {"instrument": "BTCUSDT", "side": 1, "risk": 5}, eq, LIM) == ""
    one = [{"instrument": "BTCUSDT", "side": 1, "risk": 5}]
    assert "already" in portfolio_gate(one, {"instrument": "BTCUSDT", "side": 1, "risk": 5}, eq, LIM)
    # ETH long correlated 0.9 with BTC long -> cluster 5+6=11 > 10
    corr = {"BTCUSDT": {"ETHUSDT": 0.9}, "ETHUSDT": {"BTCUSDT": 0.9}}
    assert "cluster" in portfolio_gate(one, {"instrument": "ETHUSDT", "side": 1, "risk": 6}, eq, LIM, corr)
    # opposite direction is a hedge, not a cluster
    assert portfolio_gate(one, {"instrument": "ETHUSDT", "side": -1, "risk": 6}, eq, LIM, corr) == ""
    # unknown correlation inside crypto is treated as correlated (conservative)
    assert "cluster" in portfolio_gate(one, {"instrument": "SOLUSDT", "side": 1, "risk": 6}, eq, LIM)
    three = one + [{"instrument": "US500", "side": 1, "risk": 3}, {"instrument": "NAS100", "side": -1, "risk": 3}]
    assert "max simultaneous" in portfolio_gate(three, {"instrument": "ETHUSDT", "side": -1, "risk": 1}, eq, LIM)
    assert "combined open risk" in portfolio_gate([{"instrument": "US500", "side": 1, "risk": 10}],
                                                  {"instrument": "ETHUSDT", "side": -1, "risk": 6}, eq, LIM)


def test_risk_multiplier_never_increases_risk():
    assert risk_multiplier(0.9, 3) == 1.0 and risk_multiplier(0.05, 2) == 0.25 and risk_multiplier(None, 2) == 1.0
