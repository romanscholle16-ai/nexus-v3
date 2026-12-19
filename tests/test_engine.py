"""Backtest engine timing/cost behaviour against hand calculations."""
from dataclasses import replace
import numpy as np, pandas as pd, pytest
from conftest import make_df
from nexus.backtest.engine import run_backtest, BTConfig

CFG = BTConfig(capital=1000.0, risk_per_trade=0.01, max_leverage=10, max_margin_frac=1.0)


def sig_frame(df, signal, stop, tp=None):
    s = pd.DataFrame({"signal": signal, "stop_dist": stop}, index=df.index)
    s["tp_dist"] = np.nan if tp is None else tp
    return s


def test_entry_next_open_and_stop_pnl(flat_spec):
    df = make_df([[100, 101, 99, 100], [100, 101, 99, 100], [102, 103, 101, 102], [102, 102.5, 95, 96], [96, 97, 95, 96]])
    sig = sig_frame(df, [0, 1, 1, 1, 1], [5, 5, 5, 5, 5])
    r = run_backtest(df, sig, flat_spec, "1h", CFG)
    t = r.trades[0]
    # signal at bar1 close -> fill at bar2 open 102 * (1 + (5bp + 1bp slippage for 1h)) = 102.0612
    fill = 102 * (1 + 6e-4)
    assert t.entry_price == pytest.approx(fill)
    assert t.entry_ts == df.index[2]
    # sizing: budget 10 / (5 + roundtrip/unit); roundtrip = fill*(10bp+2bp)/1e4 + 2*0.1%*fill
    per_unit = 5 + fill * (12e-4 + 0.002)
    assert t.qty == pytest.approx(int(10 / per_unit / 0.01) * 0.01)
    # stop at fill-5 = 97.0612 hit in bar3 (low 95), no gap (open 102) -> fill at stop minus 6bp
    exit_px = (fill - 5) * (1 - 6e-4)
    assert t.exit_reason == "stop" and t.exit_price == pytest.approx(exit_px)
    gross = (exit_px - fill) * t.qty
    fees = fill * t.qty * 0.001 + exit_px * t.qty * 0.001
    assert t.gross_pnl == pytest.approx(gross) and t.fees == pytest.approx(fees)
    assert t.net_pnl == pytest.approx(gross - fees)
    assert r.equity.iloc[-1] == pytest.approx(1000 + gross - fees)


def test_gap_through_stop_fills_at_open(flat_spec):
    # gap opens at 93: below the 95 stop but above the ~91 liquidation price -> stop filled at the open
    df = make_df([[100, 100, 100, 100], [100, 100, 100, 100], [100, 101, 99, 100], [93, 94, 92, 93], [93, 93, 93, 93]])
    sig = sig_frame(df, [0, 1, 1, 1, 1], [5] * 5)
    t = run_backtest(df, sig, flat_spec, "1h", CFG).trades[0]
    assert t.exit_reason == "stop"
    assert t.exit_price == pytest.approx(93 * (1 - 6e-4))   # open 93, not the stop level 95


def test_stop_before_take_profit_same_bar(flat_spec):
    df = make_df([[100] * 4, [100] * 4, [100, 100, 100, 100], [100, 120, 80, 100], [100] * 4])
    sig = sig_frame(df, [0, 1, 1, 1, 1], [5] * 5, tp=[10] * 5)
    t = run_backtest(df, sig, flat_spec, "1h", CFG).trades[0]
    assert t.exit_reason == "stop"


def test_take_profit_requires_trade_through_and_maker_fee(flat_spec):
    tp_exact = 100 * (1 + 6e-4) + 10
    df = make_df([[100] * 4, [100] * 4, [100, 100.5, 99.5, 100], [100, tp_exact, 99, 105], [105, 111, 104, 110], [110] * 4])
    sig = sig_frame(df, [0, 1, 1, 1, 1, 1], [5] * 6, tp=[10] * 6)
    t = run_backtest(df, sig, flat_spec, "1h", CFG).trades[0]
    fill = 100 * (1 + 6e-4); tp = fill + 10
    # bar3 high == tp exactly (not through) -> no fill; bar4 trades through -> filled at tp
    assert t.exit_ts == df.index[4] and t.exit_reason == "take_profit"
    assert t.exit_price == pytest.approx(tp)
    assert t.fees == pytest.approx(fill * t.qty * 0.001 + tp * t.qty * 0.0005)


def test_min_qty_rejection_never_increases_risk(flat_spec):
    spec = replace(flat_spec, min_qty=5.0, qty_step=1.0)
    df = make_df([[100] * 4] * 6)
    r = run_backtest(df, sig_frame(df, [0, 1, 1, 1, 1, 1], [5] * 6), spec, "1h", CFG)
    assert r.trades == [] and r.rejected["min_qty"] == 1   # entry only attempted on the transition


def test_funding_charged_on_actual_rates(flat_spec):
    df = make_df([[100] * 4] * 30)   # 1h bars from 2024-01-01 00:00
    sig = sig_frame(df, [0] + [1] * 29, [5] * 30)
    fund = pd.Series([0.001, -0.0005], index=pd.to_datetime(["2024-01-01 08:00", "2024-01-01 16:00"]))
    r = run_backtest(df, sig, flat_spec, "1h", CFG, funding=fund)
    t = r.trades[0]
    fill = 100 * (1 + 6e-4)
    # actual rates at 08:00 and 16:00 (mark = bar open 100); data runs to 2024-01-02 05:00, so the
    # 2024-01-02 00:00 settlement has no known rate -> conservative fallback |0.01%| charged
    expected = t.qty * 100 * 0.001 + t.qty * 100 * -0.0005 + t.qty * 100 * 0.0001
    assert t.funding == pytest.approx(expected)


def test_financing_wednesday_triple_in_engine():
    from nexus.specs.specs import get_spec
    spec = replace(get_spec("US500"), taker_fee=0.0, maker_fee=0.0, spread_bps=0.0, min_qty=0.01, qty_step=0.01)
    # daily-ish hourly bars spanning Tue 2024-01-02 .. Thu 2024-01-04
    df = make_df([[5000] * 4] * 60, start="2024-01-02 00:00")
    sig = sig_frame(df, [0] + [1] * 59, [50] * 60)
    t = run_backtest(df, sig, spec, "1h", CFG).trades[0]
    notional = t.qty * 5000 * (1 + 1e-4)  # fill price has 1bp slippage (1h), spread 0
    # rollovers at 21:00 UTC Tue (x1) and Wed (x3) while open; mark = bar open 5000
    expected = t.qty * 5000 * 0.08 / 360 * (1 + 3)
    assert t.financing == pytest.approx(expected)


def test_ledger_reconciles(flat_spec):
    from conftest import random_walk
    from nexus.strategies.families import signals
    df = random_walk(2000)
    sig = signals("ema_trend", df, {"fast": 10, "slow": 50, "atr_stop": 2.0, "direction": "both"})
    r = run_backtest(df, sig, flat_spec, "1h", CFG)
    assert len(r.trades) > 5
    assert r.equity.iloc[-1] == pytest.approx(1000 + sum(t.net_pnl for t in r.trades))
