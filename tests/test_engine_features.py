"""Hand-calculated tests for the extended execution model."""
from dataclasses import replace
import numpy as np, pandas as pd, pytest
from conftest import make_df
from nexus.backtest.engine import run_backtest, BTConfig, rollover_fee
from nexus.backtest.costs import liquidation_price

CFG = BTConfig(capital=1000.0, risk_per_trade=0.01, max_leverage=10, max_margin_frac=1.0)
SLIP = 1e-4          # 1h slippage 1bp ; flat_spec spread 10bp -> half 5bp ; total 6bp


def S(df, signal, stop, **cols):
    s = pd.DataFrame({"signal": signal, "stop_dist": stop}, index=df.index)
    for k, v in cols.items():
        s[k] = v
    return s


def test_liquidation_fee_charged_separately(flat_spec):
    # a gap bar that opens beyond BOTH the stop and the liquidation price is a forced liquidation at the
    # open, charged the separate liquidation fee = rate x liquidation price x qty (never a free exit)
    spec = replace(flat_spec, liq_fee=0.012)
    df = make_df([[100] * 4, [100] * 4, [100, 100, 99, 100], [80, 81, 79, 80], [80] * 4])
    t = run_backtest(df, S(df, [0, 1, 1, 1, 1], [5] * 5), spec, "1h", CFG).trades[0]
    entry = 100 * (1 + 6e-4)
    liq = liquidation_price(1, entry, 10, spec.mmr)
    assert t.exit_reason == "liquidation"
    assert t.liq_fee == pytest.approx(0.012 * liq * t.qty)
    assert t.net_pnl == pytest.approx(t.gross_pnl - t.fees - t.funding - t.financing - t.liq_fee - t.rollover)


def test_liquidation_path_and_fee(flat_spec):
    # stop deliberately beyond the liquidation level is rejected at entry (risk control) ...
    spec = replace(flat_spec, liq_fee=0.012)
    df = make_df([[100] * 4] * 5)
    r = run_backtest(df, S(df, [0, 1, 1, 1, 1], [15] * 5), spec, "1h", CFG)
    assert r.trades == [] and r.rejected["liq_inside_stop"] == 1
    # ... the fee formula itself: 1.2% x liquidation price x qty
    from nexus.backtest import engine as E
    liq = liquidation_price(1, 100.0, 10, 0.01)
    assert liq == pytest.approx(91.0) and 0.012 * liq * 2.0 == pytest.approx(2.184)


def test_tiered_mmr_selects_tier(flat_spec):
    spec = replace(flat_spec, margin_tiers=({"max_notional": 1000, "mmr": 0.005}, {"max_notional": None, "mmr": 0.02}))
    assert spec.mmr_for(500) == 0.005 and spec.mmr_for(5000) == 0.02


def test_rollover_formula_and_engine():
    from nexus.specs.specs import get_spec
    assert rollover_fee(100.0, 2.0, 0.0005, 3) == pytest.approx(0.3)
    spec = replace(get_spec("US500"), financing=None, taker_fee=0.0, maker_fee=0.0, spread_bps=0.0, min_qty=0.01, qty_step=0.01,
                   rollover={"rate_long": 0.0005, "rate_short": 0.0003, "settlement_utc": "16:00"})
    df = make_df([[5000] * 4] * 50, start="2024-01-02 00:00")          # spans 2 x 16:00 UTC
    t = run_backtest(df, S(df, [0] + [1] * 49, [50] * 50), spec, "1h", CFG).trades[0]
    assert t.rollover == pytest.approx(t.entry_price * t.qty * 0.0005 * 2) and t.financing == 0


def test_crypto_has_no_rollover():
    from nexus.specs.specs import get_spec
    assert get_spec("BTCUSDT").rollover is None


def test_trailing_stop_ratchets_and_exits(flat_spec):
    df = make_df([[100] * 4, [100] * 4, [100, 101, 99.5, 101], [101, 110, 101, 110], [110, 110, 104, 105], [105] * 4])
    t = run_backtest(df, S(df, [0, 1, 1, 1, 1, 1], [5] * 6, trail_dist=[3.0] * 6), flat_spec, "1h", CFG).trades[0]
    # stop: entry-5 -> close 101-3=98 -> close 110-3=107 ; bar4 low 104 <= 107 -> exit at 107*(1-6bp)
    assert t.exit_reason == "stop" and t.exit_price == pytest.approx(107 * (1 - 6e-4))


def test_limit_entry_fill_and_maker_fee(flat_spec):
    df = make_df([[100] * 4, [100] * 4, [100, 100.5, 98.9, 99.5], [99.5] * 4, [99.5] * 4])
    t = run_backtest(df, S(df, [0, 1, 1, 1, 1], [5] * 5, entry_limit_off=[0.01] * 5, limit_ttl=[2] * 5),
                     flat_spec, "1h", CFG).trades[0]
    assert t.entry_type == "limit" and t.entry_price == pytest.approx(99.0)
    assert t.fees == pytest.approx(99.0 * t.qty * 0.0005 + t.exit_price * t.qty * 0.001)


def test_limit_entry_not_filled_when_only_touched(flat_spec):
    df = make_df([[100] * 4, [100] * 4, [100, 100.5, 99.0, 99.5], [100, 101, 99.5, 100], [100] * 4])
    r = run_backtest(df, S(df, [0, 1, 1, 1, 1], [5] * 5, entry_limit_off=[0.01] * 5, limit_ttl=[2] * 5), flat_spec, "1h", CFG)
    assert r.trades == [] and r.rejected["limit_unfilled"] == 1


def test_partial_fill_capped_by_volume(flat_spec):
    df = make_df([[100] * 4] * 5); df["volume"] = 5.0       # 10% participation -> max 0.5 units
    t = run_backtest(df, S(df, [0, 1, 1, 1, 1], [5] * 5), flat_spec, "1h", CFG).trades[0]
    assert t.qty == pytest.approx(0.5) and t.partial_fill


def test_scale_out_then_breakeven(flat_spec):
    fill = 100 * (1 + 6e-4)
    df = make_df([[100] * 4, [100] * 4, [100, 100, 100, 100], [100, 111, 100, 110], [110, 110, fill - 1, 105], [105] * 4])
    r = run_backtest(df, S(df, [0, 1, 1, 1, 1, 1], [5] * 6, tp_dist=[10] * 6, tp_frac=[0.5] * 6), flat_spec, "1h", CFG)
    a, b = r.trades
    assert a.exit_reason == "take_profit_partial" and a.exit_price == pytest.approx(fill + 10)
    assert b.exit_reason == "stop" and b.exit_price == pytest.approx(fill * (1 - 6e-4))   # break-even stop
    assert a.qty + b.qty == pytest.approx(round(10 / (5 + fill * 0.0032) / 0.01) // 1 * 0.01, abs=0.011)
    assert r.equity.iloc[-1] == pytest.approx(1000 + a.net_pnl + b.net_pnl)


def test_max_qty_cap(flat_spec):
    spec = replace(flat_spec, max_qty=0.5)
    df = make_df([[100] * 4] * 5)
    assert run_backtest(df, S(df, [0, 1, 1, 1, 1], [5] * 5), spec, "1h", CFG).trades[0].qty == pytest.approx(0.5)


def test_short_side_pnl(flat_spec):
    df = make_df([[100] * 4, [100] * 4, [100, 100, 100, 100], [100, 100, 90, 90], [90, 91, 89, 90], [90] * 4])
    t = run_backtest(df, S(df, [0, -1, -1, -1, 0, 0], [5] * 6), flat_spec, "1h", CFG).trades[0]
    fill = 100 * (1 - 6e-4); exit_ = 90 * (1 + 6e-4)
    assert t.side == -1 and t.gross_pnl == pytest.approx((fill - exit_) * t.qty)
