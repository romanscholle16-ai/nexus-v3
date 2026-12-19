"""Independent financial verification of the NEXUS backtest / paper accounting.

Every expected number in this file is produced by the small reference implementation below
(`ref_*` functions), written from first principles from the documented conventions - it does NOT
call nexus.backtest.costs / CostModel or any engine helper. Engine output is compared to 1e-9.

Conventions taken from the engine docstring (nexus/backtest/engine.py:1-22) and treated as the
specification being verified:
  * signal at bar t close, execution at bar t+1 open; market orders pay half-spread + slippage
    (1h slippage = 1 bp, 1m = 3 bp) and the taker fee; resting limits/take-profits fill only on a
    trade-through and pay the maker fee
  * stop checked before take-profit; a gap through the stop fills at the open
  * funding = side x qty x contract_size x mark x rate (longs pay positive funding), owed by the
    position held into the settlement; mark = open of the bar containing the settlement
  * CFD financing = |notional| x annual_rate / day_count x days (3 on Wednesday), 21:00 UTC weekdays
  * isolated-margin liquidation price = entry x (1 - side x (1/leverage - mmr))
  * sizing: qty = floor_to_step(equity x risk / (stop_dist x cs + round-trip cost per unit))
"""
from __future__ import annotations

import datetime as dt
import itertools
import math
from dataclasses import asdict, replace
from decimal import Decimal, ROUND_FLOOR
from statistics import NormalDist

import numpy as np
import pandas as pd
import pytest

from conftest import make_df, random_walk
from nexus.backtest.engine import run_backtest, BTConfig

N01 = NormalDist()
TOL = 1e-9

# ============================================================================ reference model
SLIP_BPS = {"1m": 3.0, "1h": 1.0}       # documented per-timeframe slippage (bps)


def close_to(a, b, tol=TOL):
    return abs(a - b) <= tol * max(1.0, abs(b))


def ref_market_fill(ref, side, spread_bps, slip_bps, mult=1.0):
    """Market order pays half the quoted spread plus slippage against the trader."""
    return ref * (1.0 + side * (spread_bps / 2.0 + slip_bps) / 1e4 * mult)


def ref_fee(price, qty, cs, rate, mult=1.0):
    return abs(price * qty * cs) * rate * mult


def ref_gross(side, entry, exit_, qty, cs=1.0):
    return side * (exit_ - entry) * qty * cs


def ref_floor_step(x, step):
    if step <= 0:
        return x
    n = (Decimal(repr(float(x))) / Decimal(repr(float(step)))).to_integral_value(rounding=ROUND_FLOOR)
    return float(n * Decimal(repr(float(step))))


def ref_roundtrip_per_unit(price, cs, spread_bps, slip_bps, taker, mult=1.0):
    """Expected entry+exit market cost of one unit: full spread + 2x slippage + 2x taker fee."""
    return price * cs * ((spread_bps + 2 * slip_bps) / 1e4 + 2 * taker) * mult


def ref_size(equity, risk, fill, sd, cs, spread_bps, slip_bps, taker, step, min_qty, lev, margin_frac, mult=1.0):
    per_unit = sd * cs + ref_roundtrip_per_unit(fill, cs, spread_bps, slip_bps, taker, mult)
    q = ref_floor_step(equity * risk / per_unit, step)
    q = min(q, ref_floor_step(equity * margin_frac * lev / (fill * cs), step))
    return (q if q >= min_qty else 0.0), per_unit


def ref_liq_price(side, entry, lev, mmr):
    """Isolated margin: position is liquidated when the adverse move eats initial minus maintenance margin."""
    if side > 0:
        return entry * (1.0 - 1.0 / lev + mmr)
    return entry * (1.0 + 1.0 / lev - mmr)


def ref_liq_fee(liq_fee_rate, liq_price, qty, cs, mult=1.0):
    return liq_fee_rate * liq_price * qty * cs * mult


def ref_funding(side, qty, cs, mark, rate, mult=1.0):
    pay = side * qty * cs * mark * rate          # >0 paid, <0 received; longs pay positive funding
    return pay * mult if pay > 0 else pay / mult  # stress: pay more, receive less


def ref_financing(notional, annual_rate, day_count, day: dt.date, mult=1.0):
    days = 3 if day.weekday() == 2 else 1
    return abs(notional) * annual_rate / day_count * days * mult


# ============================================================================ fixtures / helpers
CFG = BTConfig(capital=1000.0, risk_per_trade=0.005, max_leverage=10, max_margin_frac=1.0)
ADJ = (10.0 / 2 + 1.0) / 1e4        # flat_spec: 10 bp spread -> 5 bp + 1 bp 1h slippage
TAKER, MAKER = 0.001, 0.0005


@pytest.fixture
def nf_spec(flat_spec):
    """flat_spec without funding: isolates price/fee accounting from carry."""
    return replace(flat_spec, funding=None)


def sigf(df, signal, stop, **cols):
    s = pd.DataFrame({"signal": signal, "stop_dist": stop}, index=df.index, dtype=float)
    for k, v in cols.items():
        s[k] = v
    return s


def assert_reconciles(r, capital):
    """final equity == capital + sum(net_pnl); every trade's net == gross - all costs."""
    tot = 0.0
    for t in r.trades:
        assert close_to(t.net_pnl, t.gross_pnl - t.fees - t.funding - t.financing - t.liq_fee - t.rollover)
        tot += t.net_pnl
    assert close_to(r.equity.iloc[-1], capital + tot)


def size_flat(fill, sd, equity=1000.0, risk=0.005, mult=1.0, lev=10, step=0.01, min_qty=0.01):
    q, _ = ref_size(equity, risk, fill, sd, 1.0, 10.0, 1.0, TAKER, step, min_qty, lev, 1.0, mult)
    return q


FLAT = [100, 100, 100, 100]

# ============================================================================ 1. trade P&L, fees, spread
def test_long_stop_no_gap_full_accounting(nf_spec):
    df = make_df([FLAT, FLAT, [100, 101, 99, 100.5], [100, 100.2, 96, 97], [97] * 4])
    r = run_backtest(df, sigf(df, [0, 1, 1, 1, 1], 3.0), nf_spec, "1h", CFG)
    assert len(r.trades) == 1
    t = r.trades[0]
    fill = ref_market_fill(100, +1, 10, 1)                       # 100.06
    q = size_flat(fill, 3.0)                                      # 5 / 3.320192 -> 1.50
    assert q == 1.5
    stop = fill - 3.0
    exit_ = ref_market_fill(stop, -1, 10, 1)                      # 97.001764
    gross = ref_gross(1, fill, exit_, q)
    fees = ref_fee(fill, q, 1, TAKER) + ref_fee(exit_, q, 1, TAKER)
    assert (t.entry_ts, t.exit_ts, t.exit_reason) == (df.index[2], df.index[3], "stop")
    for got, exp in [(t.entry_price, fill), (t.qty, q), (t.exit_price, exit_), (t.gross_pnl, gross),
                     (t.fees, fees), (t.net_pnl, gross - fees), (t.risk_amount, q * 3.0)]:
        assert close_to(got, exp), (got, exp)
    # mark-to-market of the entry bar: cash after entry fee + unrealised at close 100.5
    assert close_to(r.equity.iloc[2], 1000 - ref_fee(fill, q, 1, TAKER) + ref_gross(1, fill, 100.5, q))
    assert close_to(r.equity.iloc[-1], 1000 + gross - fees)
    # realised loss incl. ALL costs stays within the 0.5% risk budget for a non-gap stop
    assert -(gross - fees) <= 1000 * 0.005 + 1e-12
    assert r.assumptions["slippage_bps"] == 1.0 and r.assumptions["spread_bps"] == 10.0
    assert_reconciles(r, 1000)


def test_long_gap_through_stop_fills_at_open(nf_spec):
    df = make_df([FLAT, FLAT, [100, 101, 99, 100.5], [95, 95.5, 94, 95], [95] * 4])
    t = run_backtest(df, sigf(df, [0, 1, 1, 1, 1], 3.0), nf_spec, "1h", CFG).trades[0]
    fill = ref_market_fill(100, 1, 10, 1); q = size_flat(fill, 3.0)
    exit_ = ref_market_fill(95, -1, 10, 1)                        # open 95, NOT stop 97.06
    assert t.exit_reason == "stop" and close_to(t.exit_price, exit_)
    assert close_to(t.gross_pnl, ref_gross(1, fill, exit_, q))
    assert close_to(t.fees, ref_fee(fill, q, 1, TAKER) + ref_fee(exit_, q, 1, TAKER))


def test_short_gap_through_stop_fills_at_open(nf_spec):
    df = make_df([FLAT, FLAT, [100, 101, 99, 100.5], [104, 105, 103.5, 104], [104] * 4])
    r = run_backtest(df, sigf(df, [0, -1, -1, -1, -1], 3.0), nf_spec, "1h", CFG)
    t = r.trades[0]
    fill = ref_market_fill(100, -1, 10, 1)                        # 99.94
    q = size_flat(fill, 3.0)
    exit_ = ref_market_fill(104, +1, 10, 1)                       # buy back at open + 6bp
    assert t.side == -1 and t.exit_reason == "stop"
    assert close_to(t.entry_price, fill) and close_to(t.qty, q) and close_to(t.exit_price, exit_)
    assert close_to(t.stop, fill + 3.0)
    assert close_to(t.gross_pnl, ref_gross(-1, fill, exit_, q))
    assert t.gross_pnl < 0
    assert_reconciles(r, 1000)


def test_stop_and_tp_inside_one_bar_stop_wins(nf_spec):
    df = make_df([FLAT, FLAT, [100, 100.5, 99.5, 100], [100, 103, 96, 100], [100] * 4])
    t = run_backtest(df, sigf(df, [0, 1, 1, 1, 1], 3.0, tp_dist=2.0), nf_spec, "1h", CFG).trades[0]
    fill = ref_market_fill(100, 1, 10, 1)
    assert t.exit_reason == "stop"
    assert close_to(t.exit_price, ref_market_fill(fill - 3, -1, 10, 1))


def test_long_take_profit_trade_through_maker_fee(nf_spec):
    df = make_df([FLAT, FLAT, [100, 100.5, 99.5, 100], [100, 102.5, 99.5, 102], [102] * 4])
    r = run_backtest(df, sigf(df, [0, 1, 1, 1, 1], 3.0, tp_dist=2.0), nf_spec, "1h", CFG)
    t = r.trades[0]
    fill = ref_market_fill(100, 1, 10, 1); q = size_flat(fill, 3.0); tp = fill + 2.0
    assert t.exit_reason == "take_profit" and close_to(t.exit_price, tp)    # no spread on a resting limit
    assert close_to(t.fees, ref_fee(fill, q, 1, TAKER) + ref_fee(tp, q, 1, MAKER))
    assert close_to(t.net_pnl, ref_gross(1, fill, tp, q) - t.fees)
    assert_reconciles(r, 1000)


def test_short_take_profit(nf_spec):
    df = make_df([FLAT, FLAT, [100, 100.5, 99.5, 100], [100, 100.5, 97.5, 98], [98] * 4])
    r = run_backtest(df, sigf(df, [0, -1, -1, -1, -1], 3.0, tp_dist=2.0), nf_spec, "1h", CFG)
    t = r.trades[0]
    fill = ref_market_fill(100, -1, 10, 1); q = size_flat(fill, 3.0); tp = fill - 2.0
    assert t.exit_reason == "take_profit" and close_to(t.exit_price, tp)
    assert close_to(t.gross_pnl, ref_gross(-1, fill, tp, q)) and t.gross_pnl > 0
    assert close_to(t.fees, ref_fee(fill, q, 1, TAKER) + ref_fee(tp, q, 1, MAKER))
    assert_reconciles(r, 1000)


def test_take_profit_touch_without_trade_through_does_not_fill(nf_spec):
    fill = ref_market_fill(100, 1, 10, 1); tp = fill + 2.0
    df = make_df([FLAT, FLAT, [100, 100.5, 99.5, 100], [100, tp, 99.5, 101], [101] * 4])
    t = run_backtest(df, sigf(df, [0, 1, 1, 1, 1], 3.0, tp_dist=2.0), nf_spec, "1h", CFG).trades[0]
    assert t.exit_reason == "end_of_data"
    assert close_to(t.exit_price, ref_market_fill(101, -1, 10, 1))


def test_trailing_stop_ratchets_at_close_effective_next_bar(nf_spec):
    df = make_df([FLAT, FLAT, [100, 103.2, 99.5, 103], [103, 103.2, 100.5, 101], [101] * 4])
    t = run_backtest(df, sigf(df, [0, 1, 1, 1, 1], 3.0, trail_dist=2.0), nf_spec, "1h", CFG).trades[0]
    # bar2 close 103 -> stop max(97.06, 101) = 101; bar3 low 100.5 triggers at 101 (no gap: open 103)
    assert t.exit_reason == "stop" and close_to(t.stop, 101.0)
    assert close_to(t.exit_price, ref_market_fill(101.0, -1, 10, 1))


# ============================================================================ 2. limit entries
def test_limit_never_traded_through_no_fill(nf_spec):
    # limit = close(bar1) x (1 - 1%) = 99. bar2 low touches 99 exactly (not through), bar3 low 99.5
    df = make_df([FLAT, FLAT, [100, 100.5, 99, 100], [100, 100.5, 99.5, 100], [100] * 4, [100] * 4])
    r = run_backtest(df, sigf(df, [0, 1, 1, 1, 1, 1], 3.0, entry_limit_off=0.01, limit_ttl=2.0), nf_spec, "1h", CFG)
    assert r.trades == [] and r.rejected["limit_unfilled"] == 1
    assert (r.equity == 1000.0).all()


def test_limit_traded_through_fills_at_limit_maker_no_spread(nf_spec):
    df = make_df([FLAT, FLAT, [100, 100, 98.5, 99.5], [99.5, 100, 99, 100], [100, 100.5, 99.5, 100], [100] * 4])
    r = run_backtest(df, sigf(df, [0, 1, 1, 0, 0, 0], 3.0, entry_limit_off=0.01, limit_ttl=2.0), nf_spec, "1h", CFG)
    t = r.trades[0]
    fill = 99.0
    q = size_flat(fill, 3.0)          # sizing still budgets a taker round trip (conservative)
    exit_ = ref_market_fill(100, -1, 10, 1)     # signal exit at bar4 open
    assert t.entry_type == "limit" and close_to(t.entry_price, fill) and close_to(t.qty, q)
    assert t.exit_reason == "signal" and close_to(t.exit_price, exit_)
    assert close_to(t.fees, ref_fee(fill, q, 1, MAKER) + ref_fee(exit_, q, 1, TAKER))
    assert_reconciles(r, 1000)


def test_limit_gap_below_fills_at_better_open(nf_spec):
    df = make_df([FLAT, FLAT, [98, 99, 97.5, 98.5], [98.5] * 4, [98.5] * 4])
    t = run_backtest(df, sigf(df, [0, 1, 1, 1, 1], 3.0, entry_limit_off=0.01, limit_ttl=2.0), nf_spec, "1h", CFG).trades[0]
    assert close_to(t.entry_price, 98.0)


# ============================================================================ 3. scale-out
def test_partial_take_profit_then_breakeven_stop(nf_spec):
    df = make_df([FLAT, FLAT, [100, 100.5, 99.5, 100], [100, 102.5, 99.8, 102], [102, 102.2, 99.9, 100.2], [100.2] * 4])
    r = run_backtest(df, sigf(df, [0, 1, 1, 1, 1, 1], 3.0, tp_dist=2.0, tp_frac=0.5), nf_spec, "1h", CFG)
    fill = ref_market_fill(100, 1, 10, 1); q = size_flat(fill, 3.0); part = ref_floor_step(q * 0.5, 0.01)
    entry_fee = ref_fee(fill, q, 1, TAKER)
    t1, t2 = r.trades
    tp = fill + 2.0
    assert t1.exit_reason == "take_profit_partial" and close_to(t1.qty, part) and close_to(t1.exit_price, tp)
    assert close_to(t1.fees, entry_fee * part / q + ref_fee(tp, part, 1, MAKER))
    assert close_to(t1.gross_pnl, ref_gross(1, fill, tp, part))
    be_exit = ref_market_fill(fill, -1, 10, 1)            # stop moved to entry, fills at market
    rem = q - part
    assert t2.exit_reason == "stop" and close_to(t2.stop, fill) and close_to(t2.qty, rem)
    assert close_to(t2.exit_price, be_exit)
    assert close_to(t2.fees, entry_fee * rem / q + ref_fee(be_exit, rem, 1, TAKER))
    assert close_to(t1.risk_amount + t2.risk_amount, q * 3.0)
    assert_reconciles(r, 1000)


# Regression for a bug found by this verification (fixed): 0.03-0.02 in floats is 0.009999999999999998 < 0.01,
# which used to turn a legal 0.02/0.01 scale-out into a full take-profit.
def test_partial_take_profit_float_remainder(nf_spec):
    df = make_df([FLAT, FLAT, [100, 100.5, 99.5, 100], [100, 110, 99.5, 109], [109, 109.5, 100.5, 101], [101] * 4])
    cfg = replace(CFG, capital=60.0)
    r = run_backtest(df, sigf(df, [0, 1, 1, 1, 1, 1], 8.0, tp_dist=5.0, tp_frac=0.67), nf_spec, "1h", cfg)
    fill = ref_market_fill(100, 1, 10, 1)
    q = size_flat(fill, 8.0, equity=60.0)
    assert q == 0.03
    part = ref_floor_step(q * 0.67, 0.01)                  # 0.02 ; remainder 0.01 == min_qty -> legal
    assert part == 0.02
    assert r.trades[0].exit_reason == "take_profit_partial" and close_to(r.trades[0].qty, 0.02)
    assert close_to(r.trades[1].qty, 0.01)                  # remainder exits separately (break-even stop)
    assert_reconciles(r, 60.0)


# ============================================================================ 4. cost stress
@pytest.mark.parametrize("mult", [1.5, 2.0, 3.0])
def test_cost_mult_scales_spread_slippage_fees_and_sizing(nf_spec, mult):
    df = make_df([FLAT, FLAT, [100, 101, 99, 100.5], [100, 100.2, 96, 97], [97] * 4])
    r = run_backtest(df, sigf(df, [0, 1, 1, 1, 1], 3.0), nf_spec, "1h", CFG, cost_mult=mult)
    t = r.trades[0]
    fill = ref_market_fill(100, 1, 10, 1, mult)
    q = size_flat(fill, 3.0, mult=mult)
    exit_ = ref_market_fill(fill - 3.0, -1, 10, 1, mult)
    fees = ref_fee(fill, q, 1, TAKER, mult) + ref_fee(exit_, q, 1, TAKER, mult)
    assert close_to(t.entry_price, fill) and close_to(t.qty, q) and close_to(t.exit_price, exit_)
    assert close_to(t.fees, fees) and close_to(t.net_pnl, ref_gross(1, fill, exit_, q) - fees)
    assert_reconciles(r, 1000)


def test_volume_participation_cap(nf_spec):
    df = make_df([FLAT, FLAT, [100, 101, 99, 100.5], [100.5] * 4, [100.5] * 4])
    df["volume"] = 5.0            # 10% of 5 units = 0.5 < risk-sized 1.50
    r = run_backtest(df, sigf(df, [0, 1, 1, 1, 1], 3.0), nf_spec, "1h", CFG)
    t = r.trades[0]
    assert close_to(t.qty, 0.5) and t.partial_fill
    assert close_to(t.risk_amount, 0.5 * 3.0)


# ============================================================================ 5. funding (perps)
def _fund_bars(start):
    rows = [[100, 100.2, 99.8, 100]] * 3 + [[100.3, 100.5, 99.8, 101]] + [[101, 101.2, 100.8, 101]] * 5
    return make_df(rows, start=start)


FUND = pd.Series([0.0005, 0.0003, -0.0002],
                 index=pd.to_datetime(["2024-01-01 00:00", "2024-01-01 08:00", "2024-01-01 16:00"]))


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("mult", [1.0, 2.0])
def test_funding_at_exit_bar_open_is_owed(flat_spec, side, mult):
    df = _fund_bars("2024-01-01 04:00")                     # 04:00 .. 12:00, 08:00 is bar 4's open
    s = [0, side, side, 0, 0, 0, 0, 0, 0]                    # entry 06:00 open, exit 08:00 open
    r = run_backtest(df, sigf(df, s, 3.0), flat_spec, "1h", CFG, funding=FUND, cost_mult=mult)
    assert r.funding_source == "historical"
    t = r.trades[0]
    fill = ref_market_fill(100, side, 10, 1, mult); q = size_flat(fill, 3.0, mult=mult)
    exit_ = ref_market_fill(101, -side, 10, 1, mult)
    fund = ref_funding(side, q, 1, 101.0, 0.0003, mult)     # mark = 08:00 bar open
    assert t.exit_ts == df.index[4] and t.exit_reason == "signal"
    assert close_to(t.funding, fund)
    assert (t.funding > 0) == (side > 0)                     # long pays, short receives positive funding
    fees = ref_fee(fill, q, 1, TAKER, mult) + ref_fee(exit_, q, 1, TAKER, mult)
    assert close_to(t.net_pnl, ref_gross(side, fill, exit_, q) - fees - fund)
    assert_reconciles(r, 1000)


def test_funding_at_entry_bar_open_not_owed(flat_spec):
    df = _fund_bars("2024-01-01 04:00")
    s = [0, 0, 0, 1, 1, 1, 0, 0, 0]                         # entry at 08:00 open, exit 11:00 open
    t = run_backtest(df, sigf(df, s, 3.0), flat_spec, "1h", CFG, funding=FUND).trades[0]
    assert t.entry_ts == pd.Timestamp("2024-01-01 08:00") and t.funding == 0.0


def test_funding_intrabar_settlement_uses_bar_open_mark(flat_spec):
    df = _fund_bars("2024-01-01 04:30")                     # 08:00 falls inside the 07:30 bar (open 100.3)
    s = [0, 1, 1, 1, 0, 0, 0, 0, 0]                         # entry 06:30, exit 09:30 open
    t = run_backtest(df, sigf(df, s, 3.0), flat_spec, "1h", CFG, funding=FUND).trades[0]
    q = size_flat(ref_market_fill(100, 1, 10, 1), 3.0)
    assert close_to(t.funding, ref_funding(1, q, 1, 100.3, 0.0003))


@pytest.mark.parametrize("side", [1, -1])
def test_funding_fallback_after_history_ends_always_paid(flat_spec, side):
    """History ends at 08:00 but data runs to 20:00 -> the 16:00 settlement has no known rate and is charged
    at |fallback 0.01%| against BOTH longs and shorts (conservative)."""
    rows = [[100, 100.2, 99.8, 100]] * 4 + [[101, 101.2, 100.8, 101]] * 8 + [[102, 102.2, 101.8, 102]] * 5
    df = make_df(rows, start="2024-01-01 04:00")              # 04:00..20:00; 08:00 open 101, 16:00 open 102
    s = [0, side] + [side] * 10 + [0] * 5                     # entry 06:00, signal off at 16:00 close -> exit 17:00
    fund = pd.Series([0.0003], index=pd.to_datetime(["2024-01-01 08:00"]))
    r = run_backtest(df, sigf(df, s, 3.0), flat_spec, "1h", CFG, funding=fund)
    t = r.trades[0]
    assert r.funding_source == "historical+fallback" and t.exit_ts == pd.Timestamp("2024-01-01 17:00")
    q = size_flat(ref_market_fill(100, side, 10, 1), 3.0)
    exp = ref_funding(side, q, 1, 101.0, 0.0003) + abs(ref_funding(1, q, 1, 102.0, 0.0001))
    assert close_to(t.funding, exp)
    assert_reconciles(r, 1000)


def test_negative_funding_long_receives(flat_spec):
    fund = FUND.copy(); fund.iloc[1] = -0.0004
    df = _fund_bars("2024-01-01 04:00")
    t = run_backtest(df, sigf(df, [0, 1, 1, 0, 0, 0, 0, 0, 0], 3.0), flat_spec, "1h", CFG, funding=fund).trades[0]
    q = size_flat(ref_market_fill(100, 1, 10, 1), 3.0)
    assert close_to(t.funding, -q * 101.0 * 0.0004) and t.funding < 0


# ============================================================================ 6. CFD overnight financing
@pytest.fixture
def cfd_spec():
    from nexus.specs.specs import get_spec
    return replace(get_spec("US500"), taker_fee=TAKER, maker_fee=MAKER, spread_bps=10.0, min_qty=0.01, qty_step=0.01,
                   contract_size=1.0, max_leverage=100, mmr=0.01, margin_tiers=({"max_notional": None, "mmr": 0.01},),
                   financing={"annual_rate_long": 0.08, "annual_rate_short": 0.03, "day_count": 360})


def _cfd_df(start, opens):
    opens = list(opens)
    closes = opens[1:] + [opens[-1]]
    rows = [[o, max(o, c) + 0.2, min(o, c) - 0.2, c] for o, c in zip(opens, closes)]
    return make_df(rows, start=start)


@pytest.mark.parametrize("side,rate", [(1, 0.08), (-1, 0.03)])
def test_cfd_financing_wednesday_triple(cfd_spec, side, rate):
    start = pd.Timestamp("2024-01-02 18:00")                 # Tuesday
    idx = pd.date_range(start, periods=60, freq="1h")
    opens = np.full(60, 100.0)
    marks = {pd.Timestamp("2024-01-02 21:00"): 100.5, pd.Timestamp("2024-01-03 21:00"): 101.0,
             pd.Timestamp("2024-01-04 21:00"): 101.5}
    for ts, v in marks.items():
        opens[idx.get_loc(ts)] = v
    df = _cfd_df(start, opens)
    exit_i = idx.get_loc(pd.Timestamp("2024-01-04 21:00"))  # exit at Thursday rollover open -> still owed
    s = np.zeros(60); s[1:exit_i - 1] = side
    r = run_backtest(df, sigf(df, s, 3.0), cfd_spec, "1h", CFG)
    t = r.trades[0]
    fill = ref_market_fill(100, side, 10, 1); q = size_flat(fill, 3.0)
    exp = sum(ref_financing(m * q, rate, 360, ts.date()) for ts, m in marks.items())
    assert t.entry_ts == pd.Timestamp("2024-01-02 20:00") and t.exit_ts == pd.Timestamp("2024-01-04 21:00")
    assert close_to(t.financing, exp)
    assert t.funding == 0.0 and r.funding_source == "n/a"
    assert_reconciles(r, 1000)


def test_cfd_financing_not_owed_on_entry_rollover_and_no_weekend(cfd_spec):
    start = pd.Timestamp("2024-01-05 18:00")                 # Friday
    df = _cfd_df(start, np.full(80, 100.0))
    idx = df.index
    s = np.zeros(80); s[2:] = 1                              # signal 20:00 -> entry at Fri 21:00 rollover open
    s[idx.get_loc(pd.Timestamp("2024-01-09 01:00")):] = 0    # exit Tue 02:00
    t = run_backtest(df, sigf(df, s, 3.0), cfd_spec, "1h", CFG).trades[0]
    q = size_flat(ref_market_fill(100, 1, 10, 1), 3.0)
    assert t.entry_ts == pd.Timestamp("2024-01-05 21:00")
    # Fri 21:00 = entry (not owed); Sat/Sun none; Mon 21:00 once (x1)
    assert close_to(t.financing, ref_financing(100 * q, 0.08, 360, dt.date(2024, 1, 8)))


def test_tokenized_rollover_charge(nf_spec):
    spec = replace(nf_spec, rollover={"settlement_utc": "16:00", "rate_long": 0.0002, "rate_short": 0.0001})
    df = make_df([[100, 100.2, 99.8, 100]] * 3 + [[102, 102.2, 101.8, 102]] * 4, start="2024-01-01 13:00")
    t = run_backtest(df, sigf(df, [0, 1, 0, 0, 0, 0, 0], 3.0), spec, "1h", CFG).trades[0]
    fill = ref_market_fill(100, 1, 10, 1); q = size_flat(fill, 3.0)
    assert t.exit_ts == pd.Timestamp("2024-01-01 16:00")
    assert close_to(t.rollover, fill * q * 0.0002)          # opening price x units x rate x 1 day


# ============================================================================ 7. liquidation
@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("lev,mmr", [(10, 0.01), (20, 0.005), (3, 0.025), (100, 0.004)])
def test_liquidation_price_formula(side, lev, mmr):
    from nexus.backtest.costs import liquidation_price
    e = 123.45
    assert close_to(liquidation_price(side, e, lev, mmr), ref_liq_price(side, e, lev, mmr))
    # at the liquidation price, loss == initial margin - maintenance margin (per unit of entry notional)
    liq = ref_liq_price(side, e, lev, mmr)
    assert close_to(side * (e - liq) / e, 1 / lev - mmr)


def test_liquidation_inside_stop_rejection_boundary(nf_spec):
    df = make_df([FLAT] * 6)
    fill = ref_market_fill(100, 1, 10, 1)
    liq = ref_liq_price(1, fill, 10, 0.01)                  # 91.0546
    ok = run_backtest(df, sigf(df, [0, 1, 1, 1, 1, 1], 9.0), nf_spec, "1h", CFG)        # stop 91.06 > liq
    bad = run_backtest(df, sigf(df, [0, 1, 1, 1, 1, 1], 9.01), nf_spec, "1h", CFG)      # stop 91.05 < liq
    assert fill - 9.0 > liq > fill - 9.01
    assert len(ok.trades) == 1 and bad.trades == [] and bad.rejected["liq_inside_stop"] == 1


def test_gap_beyond_liquidation_is_forced_liquidation_with_fee(nf_spec):
    """A bar opening beyond the liquidation price is a forced liquidation at market (the open) with BTCC's
    liquidation fee (qty x liquidation price x rate): the cross-margin outcome. The loss is still at least
    the isolated-margin venue loss (margin + fee), i.e. the model is never optimistic."""
    df = make_df([FLAT, FLAT, [100, 100.5, 99.5, 100], [80, 80.5, 79, 80], [80] * 4])
    t = run_backtest(df, sigf(df, [0, 1, 1, 1, 1], 8.9), nf_spec, "1h", CFG).trades[0]
    fill = ref_market_fill(100, 1, 10, 1); q = size_flat(fill, 8.9)
    liq = ref_liq_price(1, fill, 10, 0.01)
    assert t.exit_reason == "liquidation"
    assert close_to(t.exit_price, ref_market_fill(80, -1, 10, 1))
    assert close_to(t.liq_fee, ref_liq_fee(nf_spec.liq_fee, liq, q, 1))
    venue_loss = fill * q / 10 + ref_liq_fee(nf_spec.liq_fee, liq, q, 1)
    assert -t.net_pnl >= venue_loss


def test_liquidation_only_on_gaps_beyond_liquidation_price(nf_spec):
    rng = np.random.default_rng(3)
    for seed in range(5):
        df = random_walk(800, seed=seed)
        jumps = rng.choice(len(df), 20, replace=False)
        for j in jumps:                                       # inject +-15% gaps
            f = 1 + rng.choice([-0.15, 0.15])
            df.loc[df.index[j]:, ["open", "high", "low", "close"]] *= f
        s = np.sign(np.sin(np.arange(len(df)) / 7.0)).astype(int)
        r = run_backtest(df, sigf(df, s, df["close"].to_numpy() * 0.08), nf_spec, "1h", CFG)
        for t in r.trades:
            if t.exit_reason == "liquidation":
                o = df.loc[t.exit_ts, "open"]
                liq = ref_liq_price(t.side, t.entry_price, 10, 0.01)
                assert (o <= liq) if t.side > 0 else (o >= liq)
                assert t.liq_fee > 0
            else:
                assert t.liq_fee == 0.0
        assert_reconciles(r, 1000)


# ============================================================================ 8. random-walk invariants
def _causal_signals(df, tp=False, trail=False, limit=False, tp_frac=None):
    c = df["close"]
    fast, slow = c.ewm(span=10, adjust=False).mean(), c.ewm(span=30, adjust=False).mean()
    atr = (df["high"] - df["low"]).rolling(14).mean()
    sig = np.where(fast > slow, 1, -1)
    s = pd.DataFrame({"signal": sig, "stop_dist": 2 * atr}, index=df.index)
    s.loc[atr.isna(), "signal"] = 0
    if tp:
        s["tp_dist"] = 3 * atr
    if trail:
        s["trail_dist"] = 2.5 * atr
    if limit:
        s["entry_limit_off"] = 0.002; s["limit_ttl"] = 2.0
    if tp_frac:
        s["tp_frac"] = tp_frac
    return s


def _check_trade_invariants(r, df, sig, spec, cfg, tf, mult):
    o = df["open"]; c = df["close"]; idx = df.index
    slip = SLIP_BPS[tf]
    rate = lambda maker: (spec.maker_fee if maker else spec.taker_fee)
    for t in r.trades:
        ei, xi = idx.get_loc(t.entry_ts), idx.get_loc(t.exit_ts)
        cs = spec.contract_size
        assert close_to(t.gross_pnl, ref_gross(t.side, t.entry_price, t.exit_price, t.qty, cs))
        fees = ref_fee(t.entry_price, t.qty, cs, rate(t.entry_type == "limit"), mult) + \
            ref_fee(t.exit_price, t.qty, cs, rate(t.exit_reason.startswith("take_profit")), mult)
        assert close_to(t.fees, fees), (t, fees)
        # entry price
        if t.entry_type == "market":
            assert close_to(t.entry_price, ref_market_fill(o.iloc[ei], t.side, spec.spread_bps, slip, mult))
        else:
            off = sig["entry_limit_off"]
            cands = [min(o.iloc[ei], c.iloc[j] * (1 - off.iloc[j])) if t.side > 0 else
                     max(o.iloc[ei], c.iloc[j] * (1 + off.iloc[j])) for j in (ei - 1, ei - 2) if j >= 0]
            assert any(close_to(t.entry_price, x) for x in cands)
        # exit price
        mf = lambda px: ref_market_fill(px, -t.side, spec.spread_bps, slip, mult)
        if t.exit_reason in ("signal", "time_stop"):
            assert close_to(t.exit_price, mf(o.iloc[xi]))
        elif t.exit_reason == "end_of_data":
            assert xi == len(df) - 1 and close_to(t.exit_price, mf(c.iloc[-1]))
        elif t.exit_reason == "stop":
            gap = (o.iloc[xi] < t.stop) if t.side > 0 else (o.iloc[xi] > t.stop)
            exp = mf(o.iloc[xi]) if (gap and xi > ei) else mf(t.stop)
            assert close_to(t.exit_price, exp)
            assert t.exit_price <= mf(t.stop) + 1e-9 if t.side > 0 else t.exit_price >= mf(t.stop) - 1e-9
        elif t.exit_reason.startswith("take_profit"):
            cands = [ei - 1] if t.entry_type == "market" else [ei - 1, ei - 2]
            assert any(close_to(t.exit_price, t.entry_price + t.side * sig["tp_dist"].iloc[j]) for j in cands)
        else:
            raise AssertionError(f"unexpected exit {t.exit_reason}")
        assert abs(t.qty / spec.qty_step - round(t.qty / spec.qty_step)) < 1e-6
        assert t.qty >= spec.min_qty - 1e-12


def _check_sizing(r, df, sig, spec, cfg, tf, mult):
    idx = df.index; lev = min(cfg.max_leverage, spec.max_leverage)
    for t in r.trades:
        ei = idx.get_loc(t.entry_ts)
        if t.entry_type != "market":
            continue
        sd = sig["stop_dist"].iloc[ei - 1]
        q, per_unit = ref_size(t.equity_at_entry, cfg.risk_per_trade, t.entry_price, sd, spec.contract_size,
                               spec.spread_bps, SLIP_BPS[tf], spec.taker_fee, spec.qty_step, spec.min_qty, lev,
                               cfg.max_margin_frac, mult)
        if t.partial_fill:
            assert t.qty <= q + 1e-12
        else:
            assert close_to(t.qty, q), (t.qty, q)
        # budget incl. estimated round-trip costs never exceeds risk_per_trade x equity
        assert t.qty * per_unit <= t.equity_at_entry * cfg.risk_per_trade * (1 + 1e-9)
        # realised: a non-gap stop-out loses at most the budget incl. spread, slippage and both fees
        # (carry is excluded: funding/financing cannot be known at entry)
        xi = idx.get_loc(t.exit_ts)
        gap = xi > ei and ((df["open"].iloc[xi] < t.stop) if t.side > 0 else (df["open"].iloc[xi] > t.stop))
        if t.exit_reason == "stop" and not gap:
            assert -(t.gross_pnl - t.fees) <= t.equity_at_entry * cfg.risk_per_trade * (1 + 1e-9)


def _check_funding(r, df, funding, spec, mult):
    """Recompute funding per trade from the settlement series (trades without scale-out)."""
    idx = df.index; vals = idx.values; tf = idx[1] - idx[0]
    o = df["open"].to_numpy()
    for t in r.trades:
        exp = 0.0
        at_open_exit = t.exit_reason in ("signal", "time_stop")
        for ts, rate in funding.items():
            if ts <= t.entry_ts:
                continue
            if at_open_exit and ts > t.exit_ts:
                continue
            if not at_open_exit and ts >= t.exit_ts + tf:
                continue
            bar = int(np.searchsorted(vals, np.datetime64(ts), side="right") - 1)
            exp += ref_funding(t.side, t.qty, spec.contract_size, o[bar], rate, mult)
        assert close_to(t.funding, exp), (t, exp)


@pytest.mark.parametrize("seed,start_off,mult", [(1, "0h", 1.0), (2, "30min", 1.0), (3, "0h", 2.0), (4, "30min", 1.5)])
def test_random_walk_funding_sizing_prices_reconcile(flat_spec, seed, start_off, mult):
    df = random_walk(1501, seed=seed)                           # 1501 h: last bar end is not a settlement
    df.index = df.index + pd.Timedelta(start_off)
    rng = np.random.default_rng(seed)
    f_idx = pd.date_range(df.index[0].normalize(), df.index[-1] + pd.Timedelta("1h"), freq="8h")
    funding = pd.Series(rng.normal(0, 3e-4, len(f_idx)), index=f_idx)
    sig = _causal_signals(df, tp=True)
    r = run_backtest(df, sig, flat_spec, "1h", CFG, funding=funding, cost_mult=mult)
    assert r.funding_source == "historical" and len(r.trades) > 20
    _check_trade_invariants(r, df, sig, flat_spec, CFG, "1h", mult)
    _check_sizing(r, df, sig, flat_spec, CFG, "1h", mult)
    in_window = funding[(funding.index >= df.index[0]) & (funding.index <= df.index[-1] + pd.Timedelta("1h"))]
    _check_funding(r, df, in_window, flat_spec, mult)
    assert_reconciles(r, CFG.capital)


@pytest.mark.parametrize("kw", [dict(tp=True, tp_frac=0.5), dict(trail=True), dict(limit=True, tp=True),
                                dict(limit=True, trail=True, tp=True, tp_frac=0.4)])
def test_random_walk_feature_mix_reconciles(flat_spec, kw):
    df = random_walk(2000, seed=11)
    sig = _causal_signals(df, **kw)
    for mult in (1.0, 2.0):
        r = run_backtest(df, sig, flat_spec, "1h", CFG, cost_mult=mult, max_hold_bars=40)
        assert len(r.trades) > 10
        _check_trade_invariants(r, df, sig, flat_spec, CFG, "1h", mult)
        assert_reconciles(r, CFG.capital)
        # costs only ever reduce P&L; fees strictly positive
        assert all(t.fees > 0 for t in r.trades)


def test_random_walk_cfd_financing_recompute(cfd_spec):
    df = random_walk(1200, seed=21)
    sig = _causal_signals(df)
    r = run_backtest(df, sig, cfd_spec, "1h", CFG)
    o = df["open"]; idx = df.index
    for t in r.trades:
        exp = 0.0
        at_open_exit = t.exit_reason in ("signal", "time_stop")
        d = t.entry_ts.normalize() - pd.Timedelta(days=1)
        while d <= t.exit_ts + pd.Timedelta(days=1):
            ts = d + pd.Timedelta(hours=21)
            d += pd.Timedelta(days=1)
            if ts.weekday() >= 5 or ts <= t.entry_ts or ts > idx[-1]:
                continue
            if (at_open_exit and ts > t.exit_ts) or (not at_open_exit and ts >= t.exit_ts + pd.Timedelta("1h")):
                continue
            rate = 0.08 if t.side > 0 else 0.03
            exp += ref_financing(o.loc[ts] * t.qty, rate, 360, ts.date())
        assert close_to(t.financing, exp), (t, exp)
    assert_reconciles(r, CFG.capital)


# ============================================================================ 9. no look-ahead
def _trades_before(r, ts):
    return [asdict(t) for t in r.trades if t.exit_ts < ts]


@pytest.mark.parametrize("kw", [dict(tp=True), dict(trail=True, limit=True, tp=True, tp_frac=0.5)])
def test_no_lookahead_truncation(flat_spec, kw):
    df = random_walk(1800, seed=5)
    f_idx = pd.date_range(df.index[0].normalize(), df.index[-1] + pd.Timedelta("1h"), freq="8h")
    funding = pd.Series(np.random.default_rng(5).normal(0, 3e-4, len(f_idx)), index=f_idx)
    sig = _causal_signals(df, **kw)
    full = run_backtest(df, sig, flat_spec, "1h", CFG, funding=funding)
    for k in (400, 777, 1200, 1650):
        part = run_backtest(df.iloc[:k], sig.iloc[:k], flat_spec, "1h", CFG, funding=funding)
        cut = df.index[k - 1]
        a, b = _trades_before(full, cut), _trades_before(part, cut)
        assert a == b and len(a) > 0
        pd.testing.assert_series_equal(full.equity.iloc[:k - 1], part.equity.iloc[:k - 1])


def test_no_lookahead_future_perturbation(flat_spec):
    df = random_walk(1500, seed=8)
    sig = _causal_signals(df, tp=True, trail=True)
    base = run_backtest(df, sig, flat_spec, "1h", CFG)
    k = 900
    df2 = df.copy()
    rng = np.random.default_rng(0)
    df2.iloc[k:, :4] = df2.iloc[k:, :4].to_numpy() * rng.uniform(0.7, 1.3, (len(df) - k, 1))
    df2["high"] = df2[["open", "high", "low", "close"]].max(axis=1); df2["low"] = df2[["open", "high", "low", "close"]].min(axis=1)
    sig2 = sig.copy(); sig2.iloc[k:, sig2.columns.get_loc("signal")] = -sig2["signal"].iloc[k:]
    pert = run_backtest(df2, sig2, flat_spec, "1h", CFG)
    cut = df.index[k - 1]
    assert _trades_before(base, cut) == _trades_before(pert, cut)
    pd.testing.assert_series_equal(base.equity.iloc[:k - 1], pert.equity.iloc[:k - 1])


def test_family_signals_truncation_invariant():
    from nexus.strategies.families import FAMILIES, signals
    df = random_walk(1200, seed=4, freq="15min")
    for fam, F in FAMILIES.items():
        p = {k: v[0] for k, v in F.grid.items()}
        full = signals(fam, df, p)
        for k in (500, 901):
            part = signals(fam, df.iloc[:k], p)
            pd.testing.assert_frame_equal(full.iloc[:k], part, check_dtype=False, obj=fam)


# ============================================================================ 10. risk sizing (risk.py)
def _cm(spec, tf="1h", mult=1.0):
    from nexus.backtest.costs import CostModel
    return CostModel.from_spec(spec, tf, mult)


def test_size_position_hand(flat_spec):
    from nexus.risk.risk import size_position
    r = size_position(1000, 0.005, 100.0, 3.0, 1, flat_spec, _cm(flat_spec), 10, 1.0)
    q, per_unit = ref_size(1000, 0.005, 100.0, 3.0, 1, 10, 1, TAKER, 0.01, 0.01, 10, 1.0)
    assert per_unit == pytest.approx(3.32, abs=1e-12) and q == 1.5
    assert close_to(r.qty, 1.5) and close_to(r.risk_amount, 4.5) and close_to(r.margin, 15.0)
    assert close_to(r.liq_price, ref_liq_price(1, 100, 10, 0.01))
    assert r.qty * per_unit <= 5.0 and (r.qty + 0.01) * per_unit > 5.0        # rounded DOWN, maximal


def test_size_position_min_qty_rejected_never_increased(flat_spec):
    from nexus.risk.risk import size_position
    spec = replace(flat_spec, min_qty=2.0, qty_step=1.0)
    r = size_position(1000, 0.005, 100.0, 3.0, 1, spec, _cm(spec), 10, 1.0)
    assert not r.ok and r.qty == 0 and "never increased" in r.reason


def test_size_position_open_risk_and_margin_limits(flat_spec):
    from nexus.risk.risk import size_position
    r = size_position(1000, 0.005, 100.0, 3.0, 1, flat_spec, _cm(flat_spec), 10, 1.0, open_risk=12.0,
                      max_open_risk_frac=0.015)
    assert close_to(r.qty, ref_floor_step(3.0 / 3.32, 0.01))                # budget min(5, 15-12) = 3
    r = size_position(1000, 0.005, 100.0, 3.0, 1, flat_spec, _cm(flat_spec), 10, 0.05, margin_in_use=40.0)
    assert close_to(r.qty, 1.0)                                              # free margin 10 x 10x / 100
    r = size_position(1000, 0.005, 100.0, 3.0, 1, flat_spec, _cm(flat_spec), 10, 1.0, open_risk=15.0,
                      max_open_risk_frac=0.015)
    assert not r.ok


def test_size_position_property_never_exceeds_half_percent(flat_spec):
    from nexus.risk.risk import size_position
    rng = np.random.default_rng(42)
    n_ok = 0
    for _ in range(3000):
        eq = float(rng.uniform(50, 50000)); px = float(rng.uniform(1, 70000)); sd = px * float(rng.uniform(0.001, 0.08))
        step = float(rng.choice([0.001, 0.01, 0.1, 1.0])); mult = float(rng.choice([1.0, 2.0]))
        spec = replace(flat_spec, qty_step=step, min_qty=step)
        side = int(rng.choice([1, -1]))
        r = size_position(eq, 0.005, px, sd, side, spec, _cm(spec, "1h", mult), 10, 0.5)
        per_unit = sd + ref_roundtrip_per_unit(px, 1, 10, 1, TAKER, mult)
        if r.ok:
            n_ok += 1
            assert r.qty * per_unit <= eq * 0.005 * (1 + 1e-9)
            assert abs(r.qty / step - round(r.qty / step)) < 1e-6
            margin_cap = ref_floor_step(eq * 0.5 * 10 / px, step)
            assert r.qty == pytest.approx(min(ref_floor_step(eq * 0.005 / per_unit, step), margin_cap), abs=1e-9)
        else:
            assert min(ref_floor_step(eq * 0.005 / per_unit, step), ref_floor_step(eq * 0.5 * 10 / px, step)) < step \
                or "liquidation" in r.reason
    assert n_ok > 500


def test_limit_breaches_portfolio_gate_risk_multiplier():
    from nexus.risk.risk import limit_breaches, portfolio_gate, risk_multiplier
    L = {"max_daily_loss": 0.02, "max_weekly_loss": 0.04, "max_drawdown_suspend": 0.08, "max_open_risk": 0.015,
         "max_positions": 3, "max_positions_per_instrument": 1, "max_instrument_risk": 0.01,
         "correlation_threshold": 0.7, "max_cluster_risk": 0.01}
    assert limit_breaches(98.0, 100, 100, 100, L) == ["daily loss limit 2.0%"]
    assert limit_breaches(98.01, 100, 100, 100, L) == []
    assert len(limit_breaches(92.0, 100, 100, 100, L)) == 3
    assert portfolio_gate([], {"instrument": "BTCUSDT", "side": 1, "risk": 5.0}, 1000, L) == ""
    # BTC + ETH same side: unknown correlation within crypto -> treated as correlated (cluster 1%)
    opens = [{"instrument": "BTCUSDT", "side": 1, "risk": 5.0}]
    assert "cluster" in portfolio_gate(opens, {"instrument": "ETHUSDT", "side": 1, "risk": 5.01}, 1000, L)
    assert portfolio_gate(opens, {"instrument": "ETHUSDT", "side": -1, "risk": 5.0}, 1000, L) == ""
    assert "already" in portfolio_gate(opens, {"instrument": "BTCUSDT", "side": 1, "risk": 1.0}, 1000, L)
    three = [{"instrument": s, "side": 1, "risk": 1.0} for s in ("US500", "NAS100", "BTCUSDT")]
    assert "max simultaneous" in portfolio_gate(three, {"instrument": "SOLUSDT", "side": 1, "risk": 1.0}, 1000, L)
    for w, n in [(None, 3), (0.0, 3), (0.01, 3), (0.5, 3), (2.0, 3), (0.2, 5)]:
        m = risk_multiplier(w, n)
        assert 0.25 <= m <= 1.0


# ============================================================================ 11. paper engine
def test_walk_book_hand():
    from nexus.paper.engine import walk_book
    px, f = walk_book([(99.9, 0.3), (99.8, 0.5), (99.5, 10)], 0.6)
    assert close_to(f, 0.6) and close_to(px, (0.3 * 99.9 + 0.3 * 99.8) / 0.6)
    px, f = walk_book([(100.1, 0.2), (100.3, 0.1)], 1.0)             # depth exhausted -> partial
    assert close_to(f, 0.3) and close_to(px, (0.2 * 100.1 + 0.1 * 100.3) / 0.3)
    px, f = walk_book([], 1.0)
    assert f == 0 and math.isnan(px)


def test_paper_funding_catchup_and_close_reconcile(monkeypatch):
    from sqlalchemy import select
    from nexus.core.db import (session, PaperAccount, PaperPosition, PaperOrder, EquitySnapshot, set_setting,
                               get_settings, utcnow)
    from nexus.paper import engine as E
    from nexus.specs.specs import get_spec
    st0 = get_settings()
    set_setting("system", {**st0["system"], "paused": False})
    set_setting("paper", {**st0["paper"], "enabled": True})
    set_setting("markets", {"crypto": ["BTCUSDT"], "index": []})
    try:
        E.ensure_accounts()
        with session() as s:
            if s.scalars(select(PaperPosition).where(PaperPosition.is_open == True)).first():
                pytest.skip("sandbox DB already has open paper positions")
        with session() as s:                                   # snapshot state so the sandbox DB is left untouched
            acc0 = {a.portfolio: (a.cash, a.peak_equity, a.suspended, a.suspend_reason) for a in s.scalars(select(PaperAccount))}
            snap0 = max([x.id for x in s.scalars(select(EquitySnapshot))] or [0])
        spec = get_spec("BTCUSDT"); cs = spec.contract_size
        q = {"bid": 99.95, "ask": 100.05, "last": 100.0}
        book = {"bids": [(99.9, 0.3), (99.8, 0.5), (99.5, 10.0)], "asks": [(100.1, 5.0)]}
        now = utcnow()
        opened = now - dt.timedelta(hours=30)
        # settlements strictly after open and <= now, on the 00/08/16 UTC grid
        t = opened.replace(minute=0, second=0, microsecond=0)
        t = t.replace(hour=(t.hour // 8) * 8)
        sets = []
        while t <= now:
            if t > opened:
                sets.append(t)
            t += dt.timedelta(hours=8)
        ms = lambda x: int(x.replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
        hist = {ms(sets[0]): 0.0005}                          # first settlement published, rest use current rate
        monkeypatch.setattr(E.S, "okx_ticker", lambda sym: dict(q))
        monkeypatch.setattr(E.S, "okx_funding", lambda sym: 0.0002)
        monkeypatch.setattr(E.S, "okx_funding_history", lambda sym: hist)
        monkeypatch.setattr(E.S, "okx_book", lambda sym, depth=20: book)
        monkeypatch.setattr(E, "live_bars", lambda sym, tf: random_walk(300, seed=1))
        qty, entry, entry_fee = 0.6, 100.0, 100.0 * 0.6 * cs * spec.taker_fee
        with session() as s:
            acc = s.get(PaperAccount, "crypto"); acc.cash -= entry_fee; cash0 = acc.cash
            p = PaperPosition(strategy_id=987654, portfolio="crypto", instrument="BTCUSDT", side=1, qty=qty,
                              entry_price=entry, stop_price=50.0, take_profit=None, risk_amount=30.0, margin=6.0,
                              fees_paid=entry_fee, carry_paid=0.0, last_carry_ts=opened, opened_at=opened)
            s.add(p); s.flush(); pid = p.id
        E.tick(log=lambda *a: None)
        if any(now < x <= utcnow() for x in [sets[-1] + dt.timedelta(hours=8)]):
            pytest.skip("settlement boundary crossed during the test")
        exp_carry = sum(ref_funding(1, qty, cs, q["last"], hist.get(ms(x), 0.0002)) for x in sets)
        vwap = (0.3 * 99.9 + 0.3 * 99.8) / 0.6                # strategy not live -> flattened through the bids
        gross = ref_gross(1, entry, vwap, qty, cs)
        exit_fee = ref_fee(vwap, qty, cs, spec.taker_fee)
        with session() as s:
            p = s.get(PaperPosition, pid); acc = s.get(PaperAccount, "crypto")
            assert len(sets) >= 3
            assert close_to(p.carry_paid, exp_carry)
            assert p.last_carry_ts == sets[-1]
            assert not p.is_open and close_to(p.exit_price, vwap)
            assert close_to(p.fees_paid, entry_fee + exit_fee)
            assert close_to(p.pnl_net, gross - entry_fee - exit_fee - exp_carry)
            assert close_to(acc.cash - cash0, gross - exit_fee - exp_carry)
            assert close_to(acc.cash - (cash0 + entry_fee), p.pnl_net)     # cash moved by exactly net P&L
        with session() as s:
            s.delete(s.get(PaperPosition, pid))
            for o in s.scalars(select(PaperOrder).where(PaperOrder.strategy_id == 987654)):
                s.delete(o)
            for x in s.scalars(select(EquitySnapshot).where(EquitySnapshot.id > snap0)):
                s.delete(x)
            for pf, (c, pk, su, sr) in acc0.items():
                a = s.get(PaperAccount, pf); a.cash, a.peak_equity, a.suspended, a.suspend_reason = c, pk, su, sr
    finally:
        set_setting("markets", st0["markets"]); set_setting("paper", st0["paper"]); set_setting("system", st0["system"])


# ============================================================================ 12. metrics
def test_metrics_reconcile_and_hand_sharpe_drawdown(flat_spec):
    from nexus.backtest.metrics import compute_metrics, drawdown_stats
    df = random_walk(24 * 120, seed=6)
    sig = _causal_signals(df, tp=True)
    r = run_backtest(df, sig, flat_spec, "1h", CFG)
    m = compute_metrics(r.equity, r.trades_df(), CFG.capital, 365)
    td = r.trades_df()
    assert close_to(m["net_return"], m["total_return"])
    assert close_to(m["gross_profit_total"] - m["costs_total"], td["net_pnl"].sum())
    daily = r.equity.resample("1D").last().dropna().to_numpy()
    dr = daily[1:] / daily[:-1] - 1
    sh = dr.mean() / np.sqrt(((dr - dr.mean()) ** 2).sum() / (len(dr) - 1)) * math.sqrt(365)
    assert close_to(m["sharpe"], sh)
    eq = pd.Series([100, 110, 99, 105, 120, 90, 121.0], index=pd.date_range("2024-01-01", periods=7, freq="1D"))
    d = drawdown_stats(eq)
    assert close_to(d["max_drawdown"], 0.25) and close_to(d["avg_drawdown"], (0.1 + 0.25) / 2)


# ============================================================================ 13. statistics
def _hand_moments(r):
    r = np.asarray(r, float); T = len(r); mu = r.mean()
    sd1 = math.sqrt(((r - mu) ** 2).sum() / (T - 1))
    m2 = ((r - mu) ** 2).mean(); m3 = ((r - mu) ** 3).mean(); m4 = ((r - mu) ** 4).mean()
    return mu / sd1, m3 / m2 ** 1.5, m4 / m2 ** 2, T


def _hand_dsr(r, n_trials, var_sr=None):
    """Bailey & Lopez de Prado (2014): DSR = Phi((SR - SR0) sqrt(T-1) / sqrt(1 - g3 SR + (g4-1)/4 SR^2)),
    SR0 = sqrt(V[SR]) ((1-gamma) Z^-1(1-1/N) + gamma Z^-1(1-1/(N e)))."""
    sr, g3, g4, T = _hand_moments(r)
    v = var_sr if var_sr else 1.0 / T
    gamma = 0.5772156649015329
    sr0 = 0.0 if n_trials <= 1 else math.sqrt(v) * ((1 - gamma) * N01.inv_cdf(1 - 1 / n_trials)
                                                    + gamma * N01.inv_cdf(1 - 1 / (n_trials * math.e)))
    z = (sr - sr0) * math.sqrt(T - 1) / math.sqrt(1 - g3 * sr + (g4 - 1) / 4 * sr ** 2)
    return N01.cdf(z), sr, sr0


@pytest.mark.parametrize("n_trials,var_sr", [(1, None), (10, None), (100, None), (50, 0.004)])
def test_dsr_matches_hand_formula(n_trials, var_sr):
    from nexus.validation.stats import deflated_sharpe
    rng = np.random.default_rng(123)
    r = 0.0008 + 0.01 * (np.exp(rng.normal(0, 0.5, 500)) - np.exp(0.125))     # skewed, fat-tailed
    out = deflated_sharpe(r, n_trials, var_sr)
    dsr, sr, sr0 = _hand_dsr(r, n_trials, var_sr)
    assert close_to(out["sr"], sr) and close_to(out["sr0"], sr0) and close_to(out["dsr"], dsr, 1e-9)


def test_dsr_known_anchor():
    """Fixed numeric anchor: T=4 returns would be <10 (engine refuses); use a 12-point series."""
    from nexus.validation.stats import deflated_sharpe
    r = np.array([0.02, -0.01, 0.015, 0.005, -0.004, 0.012, 0.0, 0.008, -0.006, 0.01, 0.003, -0.002])
    # hand: mean 0.00425, sd(ddof=1) 0.0087658..., SR 0.48484...
    sr, g3, g4, T = _hand_moments(r)
    assert sr == pytest.approx(0.004250 / np.std(r, ddof=1))
    assert close_to(deflated_sharpe(r, 1)["dsr"], _hand_dsr(r, 1)[0])
    assert close_to(deflated_sharpe(r, 20)["dsr"], _hand_dsr(r, 20)[0])


def test_psr_monotonic_and_dsr_penalises_trials():
    from nexus.validation.stats import deflated_sharpe
    rng = np.random.default_rng(9)
    base = rng.normal(0, 0.01, 400)
    psr = [deflated_sharpe(base + c, 1)["dsr"] for c in np.linspace(-0.002, 0.003, 21)]
    assert all(b >= a for a, b in zip(psr, psr[1:])) and psr[-1] > 0.99 and psr[0] < 0.01
    r = base + 0.001
    d = [deflated_sharpe(r, n)["dsr"] for n in (1, 2, 5, 10, 100, 1000)]
    assert all(b < a for a, b in zip(d, d[1:]))
    longer = [deflated_sharpe(np.tile(r, k), 1)["dsr"] for k in (1, 2, 4)]
    assert longer[0] < longer[1] < longer[2]


def test_expected_max_sharpe_vs_monte_carlo():
    from nexus.validation.stats import expected_max_sharpe
    rng = np.random.default_rng(0)
    for n in (10, 100, 1000):
        mc = rng.normal(0, 1, (4000, n)).max(axis=1).mean()
        assert expected_max_sharpe(n, 1.0) == pytest.approx(mc, rel=0.03)


def _hand_pbo(M, S):
    T, N = M.shape
    blocks = np.array_split(np.arange(T), S)
    def sh(x):
        sd = x.std(ddof=1); return x.mean() / sd if sd > 0 else 0.0
    def avg_rank(v):
        order = sorted(range(len(v)), key=lambda i: v[i]); ranks = [0.0] * len(v); i = 0
        while i < len(v):
            j = i
            while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                ranks[order[k]] = (i + j) / 2 + 1
            i = j + 1
        return ranks
    lams = []
    for comb in itertools.combinations(range(S), S // 2):
        is_i = np.concatenate([blocks[b] for b in comb]); oos_i = np.concatenate([blocks[b] for b in range(S) if b not in comb])
        is_sr = [sh(M[is_i, j]) for j in range(N)]; oos_sr = [sh(M[oos_i, j]) for j in range(N)]
        best = int(np.argmax(is_sr)); w = avg_rank(oos_sr)[best] / (N + 1)
        lams.append(math.log(w / (1 - w)))
    return sum(1 for x in lams if x <= 0) / len(lams), float(np.median(lams))


def test_pbo_matches_hand_cscv_and_bounds():
    from nexus.validation.stats import pbo_cscv
    rng = np.random.default_rng(1)
    M = rng.normal(0, 0.01, (240, 12))
    out = pbo_cscv(M, 8)
    p, med = _hand_pbo(M, 8)
    assert out["n_splits"] == 70 and close_to(out["pbo"], p) and close_to(out["median_logit"], med)
    assert 0.0 <= out["pbo"] <= 1.0


def test_pbo_noise_is_coin_flip_overfit_high_skill_low():
    from nexus.validation.stats import pbo_cscv
    noise = [pbo_cscv(np.random.default_rng(s).normal(0, 0.01, (400, 20)), 8)["pbo"] for s in range(20)]
    assert all(0 <= x <= 1 for x in noise)
    assert 0.35 <= float(np.mean(noise)) <= 0.70          # pure noise: IS winner is a random OOS rank (~0.5)
    # overfit by construction: each config's block means sum to zero -> IS winner is OOS loser
    rng = np.random.default_rng(2); T, N, S = 400, 20, 8
    bm = rng.normal(0, 0.01, (S, N)); bm -= bm.mean(axis=0)
    M = np.repeat(bm, T // S, axis=0) + rng.normal(0, 0.002, (T, N))
    assert pbo_cscv(M, S)["pbo"] >= 0.9
    # genuine skill: one config with persistent edge
    M = rng.normal(0, 0.01, (T, N)); M[:, 0] += 0.01
    assert pbo_cscv(M, S)["pbo"] <= 0.05


def test_monte_carlo_trades_degenerate_cases():
    from nexus.validation.stats import monte_carlo_trades
    up = monte_carlo_trades(np.ones(10), 0.005, 50)
    assert up["p_loss"] == 0.0 and up["p_dd_breach"] == 0.0 and close_to(up["ret_p50"], 1.005 ** 50 - 1)
    dn = monte_carlo_trades(-np.ones(10), 0.005, 50)
    assert dn["p_loss"] == 1.0 and close_to(dn["mdd_p95"], 1 - 0.995 ** 50)
