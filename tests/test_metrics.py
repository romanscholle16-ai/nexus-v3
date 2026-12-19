import numpy as np, pandas as pd, pytest
from nexus.backtest.metrics import compute_metrics, drawdown_stats


def test_drawdown_and_returns_hand_calc():
    idx = pd.date_range("2024-01-01", periods=4, freq="15D")
    eq = pd.Series([100, 120, 90, 110.0], index=idx)
    d = drawdown_stats(eq)
    assert d["max_drawdown"] == pytest.approx(0.25)
    tr = pd.DataFrame({"net_pnl": [20, -30, 20], "gross_pnl": [21, -29, 21], "fees": [1, 1, 1], "funding": [0, 0, 0],
                       "financing": [0, 0, 0], "risk_amount": [10, 10, 10], "bars": [1, 1, 1],
                       "liq_fee": [0, 0, 0], "rollover": [0, 0, 0], "exit_reason": ["stop"] * 3})
    m = compute_metrics(eq, tr, 100.0)
    assert m["total_return"] == pytest.approx(0.10)
    assert m["net_return"] == pytest.approx(0.10) and m["gross_return"] == pytest.approx(0.13)
    assert m["profit_factor"] == pytest.approx(40 / 30) and m["win_rate"] == pytest.approx(2 / 3)
    assert m["max_consecutive_losses"] == 1 and m["expectancy_r"] == pytest.approx(1 / 3)
    # geometric monthly average compounds to the total
    assert (1 + m["avg_monthly_geo"]) ** m["months"] == pytest.approx(1.10)
