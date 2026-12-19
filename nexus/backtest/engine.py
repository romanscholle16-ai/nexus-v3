"""Event-driven bar simulator.

Timing contract (enforced, tested):
  * A strategy's signal for bar t is computed from bars <= t and becomes known at bar t's CLOSE.
  * Orders generated at t are filled no earlier than bar t+1's OPEN (market, adverse spread+slippage).
  * Protective stops live from the bar after entry; a gap through the stop fills at the open.
  * If stop and take-profit are both touched inside one bar, the STOP is assumed first.
  * Take-profit is a resting limit: filled only if price trades THROUGH it (strictly), maker fee.
Costs: taker/maker fees, half-spread, slippage, actual historical funding (perps) applied at each
funding timestamp on mark value, overnight financing (CFD-like) per rollover incl. Wednesday triple,
isolated-margin liquidation. Sizing is risk-based (stop distance), never leverage-based.
"""
from __future__ import annotations
import datetime as dt
from dataclasses import dataclass, field, asdict
import numpy as np
import pandas as pd
from ..specs.specs import Spec
from .costs import CostModel, funding_payment, financing_charge, liquidation_price, round_qty


@dataclass
class BTConfig:
    capital: float = 300.0
    risk_per_trade: float = 0.005
    max_leverage: float = 10.0
    max_margin_frac: float = 0.5        # max fraction of equity posted as margin
    compounding: bool = True
    funding_fallback_conservative: bool = True


@dataclass
class Trade:
    entry_ts: pd.Timestamp
    exit_ts: pd.Timestamp
    side: int
    qty: float
    entry_price: float
    exit_price: float
    stop: float
    gross_pnl: float
    fees: float
    funding: float
    financing: float
    net_pnl: float
    exit_reason: str
    bars: int
    risk_amount: float
    equity_at_entry: float
    regime: str = ""

    @property
    def r_multiple(self) -> float:
        return self.net_pnl / self.risk_amount if self.risk_amount > 0 else 0.0


@dataclass
class BTResult:
    trades: list
    equity: pd.Series
    margin_used: pd.Series
    rejected: dict
    assumptions: dict
    funding_source: str = ""

    def trades_df(self) -> pd.DataFrame:
        return pd.DataFrame([asdict(t) for t in self.trades])


def _rollover_times(start: pd.Timestamp, end: pd.Timestamp, hour_utc: int = 21) -> list:
    out = []
    d = start.normalize() + pd.Timedelta(hours=hour_utc)
    if d <= start:
        d += pd.Timedelta(days=1)
    while d <= end:
        if d.weekday() < 5:     # rollovers on trading days
            out.append(d)
        d += pd.Timedelta(days=1)
    return out


def run_backtest(df: pd.DataFrame, sig: pd.DataFrame, spec: Spec, tf: str, cfg: BTConfig | None = None,
                 funding: pd.Series | None = None, cost_mult: float = 1.0,
                 regimes: pd.Series | None = None, max_hold_bars: int | None = None) -> BTResult:
    """df: OHLCV indexed by bar open time. sig: columns signal(-1/0/1), stop_dist, tp_dist (NaN ok)."""
    cfg = cfg or BTConfig()
    cm = CostModel.from_spec(spec, tf, cost_mult)
    lev = min(cfg.max_leverage, spec.max_leverage)
    o = df["open"].to_numpy(float); h = df["high"].to_numpy(float)
    l = df["low"].to_numpy(float); c = df["close"].to_numpy(float)
    idx = df.index
    s_sig = sig["signal"].reindex(idx).fillna(0).to_numpy(int)
    s_stop = sig["stop_dist"].reindex(idx).to_numpy(float)
    s_tp = sig["tp_dist"].reindex(idx).to_numpy(float) if "tp_dist" in sig else np.full(len(idx), np.nan)
    reg = regimes.reindex(idx).fillna("unknown").to_numpy() if regimes is not None else None
    cs = spec.contract_size
    tf_delta = pd.Timedelta(idx[1] - idx[0]) if len(idx) > 1 else pd.Timedelta(0)

    # funding events -> map to bar index in which they occur (applied at that bar's open price)
    # carry events are mapped to the bar CONTAINING their timestamp and charged if the position
    # was opened before the event time (conservative: a position closed later in that bar still pays)
    fund_events: dict[int, list] = {}
    funding_source = "n/a"
    vals = idx.values
    def _bar_of(t):
        return int(np.searchsorted(vals, np.datetime64(t), side="right") - 1)
    if spec.is_perp:
        covered_until = None
        if funding is not None and len(funding):
            funding = funding[(funding.index >= idx[0]) & (funding.index <= idx[-1] + tf_delta)]
            if len(funding):
                funding_source = "historical"
                for t, r in zip(funding.index, funding.to_numpy(float)):
                    p = _bar_of(t)
                    if 0 <= p < len(idx):
                        fund_events.setdefault(p, []).append((t, float(r)))
                covered_until = funding.index[-1]
        if covered_until is None or covered_until < idx[-1] - pd.Timedelta(hours=8):
            funding_source = "historical+fallback" if covered_until is not None else "fallback"
            t = (idx[0] if covered_until is None else covered_until).normalize()
            while t <= idx[-1]:
                if covered_until is None or t > covered_until:
                    p = _bar_of(t)
                    if p >= 0:
                        fund_events.setdefault(p, []).append((t, None))  # None => conservative fallback
                t += pd.Timedelta(hours=8)
    roll_bars: dict[int, list] = {}
    if spec.financing:
        for t in _rollover_times(idx[0], idx[-1] + tf_delta):
            p = _bar_of(t)
            if 0 <= p < len(idx):
                roll_bars.setdefault(p, []).append(t)

    equity_cash = cfg.capital
    eq = np.empty(len(idx)); mu = np.zeros(len(idx))
    trades: list[Trade] = []
    rejected = {"min_qty": 0, "margin": 0, "invalid_stop": 0}
    pos = 0; qty = 0.0; entry = stop = tp = liq = 0.0; entry_i = 0; fees_acc = fund_acc = fin_acc = 0.0
    risk_amt = 0.0; eq_entry = 0.0; margin = 0.0; entry_reg = ""
    pending = None  # (desired_side, stop_dist, tp_dist) decided at previous close

    def close_pos(i, price, reason, maker=False):
        nonlocal pos, qty, equity_cash, fees_acc
        fee = cm.fee(price * qty * cs, maker=maker)
        fees_acc += fee
        gross = pos * (price - entry) * qty * cs
        net = gross - fees_acc - fund_acc - fin_acc
        equity_cash += gross - fee   # entry fee/funding/financing already deducted from cash
        trades.append(Trade(idx[entry_i], idx[i], pos, qty, entry, price, stop, gross, fees_acc, fund_acc,
                            fin_acc, net, reason, i - entry_i, risk_amt, eq_entry, entry_reg))
        pos = 0; qty = 0.0

    def carry(i, at_open: bool):
        nonlocal equity_cash, fund_acc, fin_acc
        if pos == 0:
            return
        for t, r in fund_events.get(i, ()):
            if (t == idx[i]) != at_open or t <= idx[entry_i]:
                continue
            if r is None:
                pay = abs(funding_payment(1, qty, cs, o[i], spec.funding["fallback_rate_per_8h"]))
            else:
                pay = funding_payment(pos, qty, cs, o[i], r)
            pay = pay * cost_mult if pay > 0 else pay / cost_mult      # stress: pay more, receive less
            fund_acc += pay; equity_cash -= pay
        for t in roll_bars.get(i, ()):
            if (t == idx[i]) != at_open or t <= idx[entry_i]:
                continue
            ch = financing_charge(pos, o[i] * qty * cs, spec.financing, t.date()) * cost_mult
            fin_acc += ch; equity_cash -= ch

    for i in range(len(idx)):
        # 0) settlements exactly at this bar's open are owed by the position held into the open
        carry(i, True)
        # 1) execute order decided at the previous close, at this bar's open
        if pending is not None:
            want, sd, tpd = pending; pending = None
            if pos != 0 and want != pos:
                close_pos(i, cm.market_fill(o[i], -pos), "signal")
            if want != 0 and pos == 0:
                fill = cm.market_fill(o[i], want)
                if not (sd > 0 and np.isfinite(sd)):
                    rejected["invalid_stop"] += 1
                else:
                    base = equity_cash if cfg.compounding else cfg.capital
                    budget = base * cfg.risk_per_trade
                    per_unit = sd * cs + cm.roundtrip_cost_per_unit(fill, cs)
                    q = round_qty(budget / per_unit, spec.qty_step)
                    max_q = round_qty(base * cfg.max_margin_frac * lev / (fill * cs), spec.qty_step)
                    q = min(q, max_q)
                    liq_chk = liquidation_price(want, fill, lev, spec.mmr)
                    stop_chk = fill - want * sd
                    if q < spec.min_qty:
                        rejected["min_qty" if max_q >= spec.min_qty else "margin"] += 1
                    elif (want > 0 and liq_chk >= stop_chk) or (want < 0 and liq_chk <= stop_chk):
                        rejected["liq_inside_stop"] = rejected.get("liq_inside_stop", 0) + 1
                    else:
                        pos, qty, entry, entry_i = want, q, fill, i
                        stop = fill - want * sd
                        tp = fill + want * tpd if (tpd is not None and np.isfinite(tpd) and tpd > 0) else np.nan
                        liq = liquidation_price(want, fill, lev, spec.mmr)
                        margin = fill * q * cs / lev
                        fees_acc = cm.fee(fill * q * cs); fund_acc = fin_acc = 0.0
                        equity_cash -= fees_acc
                        risk_amt = q * cs * sd; eq_entry = base
                        entry_reg = reg[i - 1] if (reg is not None and i > 0) else ""
        # 2) carry costs occurring inside this bar (after its open)
        carry(i, False)
        # 3) intrabar protective exits (from the entry bar onward, stop first)
        if pos != 0:
            if pos > 0:
                hit_liq = l[i] <= liq and liq > stop
                hit_stop = l[i] <= stop
                hit_tp = np.isfinite(tp) and h[i] > tp
            else:
                hit_liq = h[i] >= liq and liq < stop
                hit_stop = h[i] >= stop
                hit_tp = np.isfinite(tp) and l[i] < tp
            if hit_stop or hit_liq:
                if hit_liq and not hit_stop:
                    px = liq
                    close_pos(i, px, "liquidation")
                else:
                    gap = (o[i] < stop) if pos > 0 else (o[i] > stop)
                    trig = o[i] if (gap and i > entry_i) else stop
                    close_pos(i, cm.market_fill(trig, -pos), "stop")
            elif hit_tp:
                close_pos(i, tp, "take_profit", maker=True)
            elif max_hold_bars and i - entry_i >= max_hold_bars:
                pending = (0, np.nan, np.nan)
        # 4) mark to market and read the signal at this bar's close
        unreal = pos * (c[i] - entry) * qty * cs if pos != 0 else 0.0
        eq[i] = equity_cash + unreal
        mu[i] = margin / eq[i] if pos != 0 and eq[i] > 0 else 0.0
        # entries only on signal TRANSITIONS (no chasing a stale signal after a stop-out or a
        # rejected order); exits/reversals whenever the desired position differs from the held one
        if pending is None and i < len(idx) - 1:
            want = int(s_sig[i])
            changed = i > 0 and want != int(s_sig[i - 1])   # a signal already on at window start is not entered
            if (pos != 0 and want != pos) or (pos == 0 and want != 0 and changed):
                pending = (want, s_stop[i], s_tp[i])
    if pos != 0:  # close at the final close for accounting (marked as end_of_data)
        close_pos(len(idx) - 1, cm.market_fill(c[-1], -pos), "end_of_data")
        eq[-1] = equity_cash
    assumptions = {"fill": "next_bar_open_market", "spread_bps": cm.spread_bps, "slippage_bps": cm.slippage_bps,
                   "taker_fee": cm.taker_fee, "maker_fee": cm.maker_fee, "cost_mult": cost_mult,
                   "leverage_cap": lev, "risk_per_trade": cfg.risk_per_trade, "capital": cfg.capital,
                   "funding": funding_source, "financing": bool(spec.financing), "spec_version": spec.version}
    return BTResult(trades, pd.Series(eq, index=idx), pd.Series(mu, index=idx), rejected, assumptions, funding_source)
