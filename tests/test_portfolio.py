import pandas as pd, pytest
from nexus.portfolio.portfolio import replay

L = {"max_trade_risk": 0.01, "max_open_risk": 0.015, "max_daily_loss": 0.02, "max_weekly_loss": 0.04,
     "max_drawdown_suspend": 0.08}


def T(e, x, pnl, risk=10.0):
    return {"entry_ts": pd.Timestamp(e), "exit_ts": pd.Timestamp(x), "net_pnl": pnl, "risk_amount": risk}


def test_replay_rescales_r_multiples():
    tr = pd.DataFrame([T("2024-01-01 00:00", "2024-01-01 05:00", 20.0), T("2024-01-02", "2024-01-02 03:00", -10.0)])
    r = replay(tr, 1000, L)
    # +2R at 1% of 1000 = +20 -> 1020 ; -1R at 1% of 1020 = -10.2 -> 1009.8
    assert r["equity"].iloc[-1] == pytest.approx(1009.8)


def test_open_risk_limit_skips_overlapping_trades():
    tr = pd.DataFrame([T("2024-01-01 00:00", "2024-01-01 10:00", 10), T("2024-01-01 01:00", "2024-01-01 09:00", 10)])
    r = replay(tr, 1000, L)        # second trade would take open risk to 2% > 1.5%
    assert r["skipped"]["open_risk"] == 1 and r["accepted"] == 1


def test_daily_loss_halt():
    tr = pd.DataFrame([T("2024-01-01 00:00", "2024-01-01 01:00", -25), T("2024-01-01 02:00", "2024-01-01 03:00", 10)])
    r = replay(tr, 1000, L)        # -2.5% -> no more entries that day
    assert r["skipped"]["daily_loss"] == 1
