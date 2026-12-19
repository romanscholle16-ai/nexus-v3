"""Regression tests for defects found by the independent adversarial review."""
import numpy as np, pandas as pd, pytest
from dataclasses import replace
from conftest import make_df, random_walk
from nexus.backtest.engine import run_backtest, BTConfig

CFG = BTConfig(capital=1000.0, risk_per_trade=0.01, max_leverage=10, max_margin_frac=1.0)


def _sig(df, s, stop):
    return pd.DataFrame({"signal": s, "stop_dist": stop, "tp_dist": np.nan}, index=df.index)


def test_funding_at_exit_bar_open_is_charged(flat_spec):
    # 4h bars; exit fills at the 08:00 bar open, exactly a settlement time -> funding owed
    df = make_df([[100] * 4] * 4, freq="4h")
    fund = pd.Series([0.001], index=pd.to_datetime(["2024-01-01 08:00"]))
    r = run_backtest(df, _sig(df, [1, 1, 0, 0], [5] * 4), flat_spec, "4h", CFG, funding=fund)
    # signal at bar0 close is the start-of-window state (not a transition) -> no trade
    assert r.trades == []
    r = run_backtest(df, _sig(df, [0, 1, 0, 0], [5] * 4), flat_spec, "4h", CFG, funding=fund)
    t = r.trades[0]       # entered 08:00 open... settlement at entry time is NOT owed
    assert t.funding == 0
    df5 = make_df([[100] * 4] * 5, freq="4h")
    r = run_backtest(df5, _sig(df5, [0, 1, 1, 0, 0], [5] * 5), flat_spec, "4h", CFG,
                     funding=pd.Series([0.001], index=pd.to_datetime(["2024-01-01 12:00"])))
    t = r.trades[0]       # held 08:00 -> exit at 16:00 open; 12:00 settlement owed
    assert t.funding == pytest.approx(t.qty * 100 * 0.001)
    r = run_backtest(df5, _sig(df5, [0, 1, 1, 0, 0], [5] * 5), flat_spec, "4h", CFG,
                     funding=pd.Series([0.001], index=pd.to_datetime(["2024-01-01 16:00"])))
    assert r.trades[0].funding == pytest.approx(r.trades[0].qty * 100 * 0.001)   # exit-at-settlement owed


def test_engine_rejects_liquidation_inside_stop(flat_spec):
    df = make_df([[100] * 4] * 5)
    r = run_backtest(df, _sig(df, [0, 1, 1, 1, 1], [15] * 5), flat_spec, "1h", CFG)   # liq ~91 > stop 85
    assert r.trades == [] and r.rejected.get("liq_inside_stop") == 1


def test_cost_stress_reduces_funding_receipts(flat_spec):
    df = make_df([[100] * 4] * 5, freq="4h")
    fund = pd.Series([-0.001], index=pd.to_datetime(["2024-01-01 12:00"]))
    a = run_backtest(df, _sig(df, [0, 1, 1, 0, 0], [5] * 5), flat_spec, "4h", CFG, funding=fund).trades[0]
    b = run_backtest(df, _sig(df, [0, 1, 1, 0, 0], [5] * 5), flat_spec, "4h", CFG, funding=fund, cost_mult=2).trades[0]
    assert a.funding < 0 and b.funding / b.qty == pytest.approx(a.funding / a.qty / 2)


def test_common_calendar_holdout_and_trial_floor(monkeypatch):
    from nexus.validation import context as C
    idx1 = pd.date_range("2024-01-01", "2026-12-01", freq="1h")
    idx2 = pd.date_range("2020-01-01", "2026-12-01", freq="1D")
    a = C.split_plan("TESTA", "1h", idx1, "crypto"); b = C.split_plan("TESTA", "4h", idx2[:3000], "crypto")
    h = C.holdout_start("crypto")
    assert a[1] == h and a[0] < h
    from nexus.validation.pipeline import n_trials
    class Ctx: portfolio = "crypto"
    assert n_trials(Ctx(), 100)[0] >= 100


def test_opening_range_bar_size_not_fooled_by_session_gap():
    from nexus.strategies.families import opening_range
    days = pd.bdate_range("2024-01-02", periods=20)
    idx = pd.DatetimeIndex(np.concatenate([pd.date_range(d + pd.Timedelta(hours=14, minutes=30), periods=13, freq="30min").values for d in days]))
    df = random_walk(len(idx), seed=5); df.index = idx
    p = {"or_bars": 2, "window_bars": 6, "max_hold": 12, "stop_frac": 0.5, "direction": "both", "session_tz": "America/New_York"}
    full = opening_range(df, p)["signal"]
    part = opening_range(df.iloc[12:], p)["signal"]     # frame starts on a session's LAST bar
    cut = 13 * 4                                          # after warm-up in both frames
    assert full.iloc[cut:].abs().sum() > 0
    pd.testing.assert_series_equal(full.iloc[cut:], part.iloc[cut - 12:], check_names=False)
