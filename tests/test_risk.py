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
