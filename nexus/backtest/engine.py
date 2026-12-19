"""Event-driven bar simulator.

Timing contract (enforced, tested):
  * A strategy's signal for bar t is computed from bars <= t and becomes known at bar t's CLOSE.
  * Orders generated at t are executed no earlier than bar t+1's OPEN.
      - market entry: adverse half-spread + slippage, taker fee
      - limit entry (sig.entry_limit_off > 0): resting at close_t*(1-side*off) for limit_ttl bars,
        fills only if price trades THROUGH the limit (at the better of open/limit), maker fee,
        otherwise cancelled (counted as limit_unfilled)
  * Partial fills: fill qty is capped at `participation` x bar volume (crypto only; index volume
    from a cash index is not tradable volume). The unfilled remainder is cancelled.
  * Protective stops live from the entry bar; a gap through the stop fills at the open.
  * If stop and take-profit are both touched inside one bar, the STOP is assumed first.
  * Take-profit is a resting limit filled only if price trades THROUGH it, maker fee. With
    tp_frac < 1 only that fraction is closed (scale-out) and the stop moves to break-even.
  * Trailing stop (sig.trail_dist): ratcheted at each bar close, effective from the next bar.
Costs: fees, spread, slippage, actual historical funding (perps) at each settlement on position
value, CFD overnight financing per rollover incl. Wednesday triple, tokenized-product rollover
(opening price x qty x rate x days at 16:00 UTC). Liquidation price uses the tiered maintenance
margin rate; entries whose liquidation price is inside the stop are rejected, so liquidation happens
only when a bar OPENS beyond the liquidation price: forced close at the open plus a SEPARATE
liquidation fee (qty x liquidation price x rate) - the cross-margin outcome, conservative for isolated. Sizing is risk-based (stop distance),
never leverage-based; orders above max_qty are capped, below min_qty rejected.
"""
from __future__ import annotations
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
    participation: float = 0.10         # max fraction of bar volume one order may take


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
    liq_fee: float = 0.0
    rollover: float = 0.0
    entry_type: str = "market"
    partial_fill: bool = False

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
    exposure: float = 0.0

    def trades_df(self) -> pd.DataFrame:
        return pd.DataFrame([asdict(t) for t in self.trades])


def _rollover_times(start: pd.Timestamp, end: pd.Timestamp, hour_utc: int = 21, weekdays_only=True) -> list:
    out = []
    d = start.normalize() + pd.Timedelta(hours=hour_utc)
    if d <= start:
        d += pd.Timedelta(days=1)
    while d <= end:
        if not weekdays_only or d.weekday() < 5:
            out.append(d)
        d += pd.Timedelta(days=1)
    return out


def _col(sig, name, idx, default=np.nan):
    return sig[name].reindex(idx).to_numpy(float) if name in sig else np.full(len(idx), default)


class _Pos:
    __slots__ = ("side", "qty", "entry", "entry_i", "stop", "tp", "tp_frac", "liq", "margin", "fees", "fund",
                 "fin", "roll", "risk", "eq_entry", "reg", "entry_type", "partial", "trail")

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


def run_backtest(df: pd.DataFrame, sig: pd.DataFrame, spec: Spec, tf: str, cfg: BTConfig | None = None,
                 funding: pd.Series | None = None, cost_mult: float = 1.0,
                 regimes: pd.Series | None = None, max_hold_bars: int | None = None) -> BTResult:
    """df: OHLCV indexed by bar open time. sig columns: signal(-1/0/1), stop_dist, optional tp_dist,
    tp_frac, trail_dist, entry_limit_off, limit_ttl."""
    cfg = cfg or BTConfig()
    cm = CostModel.from_spec(spec, tf, cost_mult)
    lev = min(cfg.max_leverage, spec.max_leverage)
    o = df["open"].to_numpy(float); h = df["high"].to_numpy(float)
    l = df["low"].to_numpy(float); c = df["close"].to_numpy(float); vol = df["volume"].to_numpy(float)
    idx = df.index
    n = len(idx)
    s_sig = sig["signal"].reindex(idx).fillna(0).to_numpy(int)
    s_stop = _col(sig, "stop_dist", idx); s_tp = _col(sig, "tp_dist", idx)
    s_tpf = _col(sig, "tp_frac", idx, 1.0); s_trail = _col(sig, "trail_dist", idx)
    s_lim = _col(sig, "entry_limit_off", idx, 0.0); s_ttl = _col(sig, "limit_ttl", idx, 1.0)
    reg = regimes.reindex(idx).fillna("unknown").to_numpy() if regimes is not None else None
    cs = spec.contract_size
    use_participation = spec.portfolio == "crypto"
    tf_delta = pd.Series(idx).diff().dropna().min() if n > 1 else pd.Timedelta(0)

    # ---- carry events mapped to the bar containing their timestamp
    vals = idx.values
    def _bar_of(t):
        return int(np.searchsorted(vals, np.datetime64(t), side="right") - 1)
    fund_events: dict[int, list] = {}
    funding_source = "n/a"
    if spec.is_perp:
        covered_until = None
        if funding is not None and len(funding):
            funding = funding[(funding.index >= idx[0]) & (funding.index <= idx[-1] + tf_delta)]
            if len(funding):
                funding_source = "historical"
                for t, r in zip(funding.index, funding.to_numpy(float)):
                    p = _bar_of(t)
                    if 0 <= p < n:
                        fund_events.setdefault(p, []).append((t, float(r)))
                covered_until = funding.index[-1]
        if covered_until is None or covered_until < idx[-1] - pd.Timedelta(hours=8):
            funding_source = "historical+fallback" if covered_until is not None else "fallback"
            t = (idx[0] if covered_until is None else covered_until).normalize()
            while t <= idx[-1]:
                if covered_until is None or t > covered_until:
                    p = _bar_of(t)
                    if p >= 0:
                        fund_events.setdefault(p, []).append((t, None))   # None => conservative fallback
                t += pd.Timedelta(hours=8)
    roll_bars: dict[int, list] = {}
    if spec.financing:
        for t in _rollover_times(idx[0], idx[-1] + tf_delta):
            p = _bar_of(t)
            if 0 <= p < n:
                roll_bars.setdefault(p, []).append(t)
    tok_bars: dict[int, list] = {}
    if spec.rollover:   # tokenized-product rollover (only when the spec defines one)
        hr = int(str(spec.rollover.get("settlement_utc", "16:00"))[:2])
        for t in _rollover_times(idx[0], idx[-1] + tf_delta, hr, weekdays_only=False):
            p = _bar_of(t)
            if 0 <= p < n:
                tok_bars.setdefault(p, []).append(t)

    equity_cash = cfg.capital
    eq = np.empty(n); mu = np.zeros(n)
    trades: list[Trade] = []
    rejected = {"min_qty": 0, "margin": 0, "invalid_stop": 0, "liq_inside_stop": 0, "limit_unfilled": 0, "partial_fill": 0}
    P: _Pos | None = None
    pending = None          # ("market"|"limit", side, stop_dist, tp_dist, tp_frac, trail, limit_px, expires_i)
    exit_pending = False
    in_pos_bars = 0

    def close(i, price, reason, maker=False, qty=None, extra_liq_fee=0.0):
        """Close qty (default all) of the open position; costs accrued so far are allocated pro rata."""
        nonlocal P, equity_cash
        q = P.qty if qty is None else qty
        f = q / P.qty
        fee = cm.fee(price * q * cs, maker=maker)
        gross = P.side * (price - P.entry) * q * cs
        fees = P.fees * f + fee; fund = P.fund * f; fin = P.fin * f; roll = P.roll * f
        net = gross - fees - fund - fin - roll - extra_liq_fee
        equity_cash += gross - fee - extra_liq_fee     # carry & entry fee were already deducted from cash
        trades.append(Trade(idx[P.entry_i], idx[i], P.side, q, P.entry, price, P.stop, gross, fees, fund, fin, net,
                            reason, i - P.entry_i, P.risk * f, P.eq_entry, P.reg, extra_liq_fee, roll,
                            P.entry_type, P.partial))
        if qty is None or q >= P.qty - 1e-12:
            P = None
        else:
            P.qty -= q; P.fees -= P.fees * f; P.fund -= P.fund * f; P.fin -= P.fin * f; P.roll -= P.roll * f
            P.risk -= P.risk * f; P.margin -= P.margin * f

    def carry(i, at_open: bool):
        nonlocal equity_cash
        if P is None:
            return
        t0 = idx[P.entry_i]
        for t, r in fund_events.get(i, ()):
            if (t == idx[i]) != at_open or t <= t0:
                continue
            if r is None:
                pay = abs(funding_payment(1, P.qty, cs, o[i], spec.funding["fallback_rate_per_8h"]))
            else:
                pay = funding_payment(P.side, P.qty, cs, o[i], r)
            pay = pay * cost_mult if pay > 0 else pay / cost_mult      # stress: pay more, receive less
            P.fund += pay; equity_cash -= pay
        for t in roll_bars.get(i, ()):
            if (t == idx[i]) != at_open or t <= t0:
                continue
            ch = financing_charge(P.side, o[i] * P.qty * cs, spec.financing, t.date()) * cost_mult
            P.fin += ch; equity_cash -= ch
        for t in tok_bars.get(i, ()):
            if (t == idx[i]) != at_open or t <= t0:
                continue
            rate = spec.rollover["rate_long"] if P.side > 0 else spec.rollover["rate_short"]
            ch = rollover_fee(P.entry, P.qty * cs, rate, 1) * cost_mult
            P.roll += ch; equity_cash -= ch

    def open_pos(i, side, fill, sd, tpd, tpf, trail, entry_type):
        nonlocal P, equity_cash
        base = equity_cash if cfg.compounding else cfg.capital
        per_unit = sd * cs + cm.roundtrip_cost_per_unit(fill, cs)
        q = round_qty(base * cfg.risk_per_trade / per_unit, spec.qty_step)
        max_q = round_qty(base * cfg.max_margin_frac * lev / (fill * cs), spec.qty_step)
        q = min(q, max_q)
        if spec.max_qty:
            q = min(q, spec.max_qty)
        if q < spec.min_qty:
            rejected["min_qty" if max_q >= spec.min_qty else "margin"] += 1
            return
        partial = False
        if use_participation and vol[i] > 0:
            cap = round_qty(cfg.participation * vol[i] / cs, spec.qty_step)
            if cap < q:
                if cap < spec.min_qty:
                    rejected["partial_fill"] += 1; return
                q, partial = cap, True; rejected["partial_fill"] += 1
        mmr = spec.mmr_for(fill * q * cs)
        liq = liquidation_price(side, fill, lev, mmr)
        stop = fill - side * sd
        if (side > 0 and liq >= stop) or (side < 0 and liq <= stop):
            rejected["liq_inside_stop"] += 1; return
        fee = cm.fee(fill * q * cs, maker=(entry_type == "limit"))
        equity_cash -= fee
        P = _Pos(side=side, qty=q, entry=fill, entry_i=i, stop=stop,
                 tp=fill + side * tpd if (np.isfinite(tpd) and tpd > 0) else np.nan,
                 tp_frac=float(tpf) if np.isfinite(tpf) and 0 < tpf < 1 else 1.0, liq=liq,
                 margin=fill * q * cs / lev, fees=fee, fund=0.0, fin=0.0, roll=0.0, risk=q * cs * sd, eq_entry=base,
                 reg=reg[i - 1] if (reg is not None and i > 0) else "", entry_type=entry_type, partial=partial,
                 trail=trail)

    for i in range(n):
        carry(i, True)                      # 0) settlements at this bar's open are owed by the held position
        # 1) orders decided at the previous close
        if exit_pending and P is not None:
            close(i, cm.market_fill(o[i], -P.side), "signal" if not isinstance(exit_pending, str) else exit_pending)
        exit_pending = False
        if pending is not None and P is None:
            kind, side, sd, tpd, tpf, trail, lpx, exp_i = pending
            if not (sd > 0 and np.isfinite(sd)):
                rejected["invalid_stop"] += 1; pending = None
            elif kind == "market":
                open_pos(i, side, cm.market_fill(o[i], side), sd, tpd, tpf, trail, "market"); pending = None
            else:
                through = (l[i] < lpx) if side > 0 else (h[i] > lpx)
                if through:
                    fill = min(o[i], lpx) if side > 0 else max(o[i], lpx)
                    open_pos(i, side, fill, sd, tpd, tpf, trail, "limit"); pending = None
                elif i >= exp_i:
                    rejected["limit_unfilled"] += 1; pending = None
        # 2) carry inside the bar
        carry(i, False)
        # 3) intrabar exits: liquidation / stop first, then take-profit
        if P is not None:
            s = P.side
            hit_stop = l[i] <= P.stop if s > 0 else h[i] >= P.stop
            hit_liq = (l[i] <= P.liq and P.liq > P.stop) if s > 0 else (h[i] >= P.liq and P.liq < P.stop)
            hit_tp = np.isfinite(P.tp) and (h[i] > P.tp if s > 0 else l[i] < P.tp)
            if hit_stop:
                gap = (o[i] < P.stop) if s > 0 else (o[i] > P.stop)
                gap_liq = gap and i > P.entry_i and ((o[i] <= P.liq) if s > 0 else (o[i] >= P.liq))
                if gap_liq:
                    # the bar opened beyond the liquidation price: the venue force-closes at market (the open)
                    # and charges the liquidation fee (qty x liquidation price x rate). This is the cross-margin
                    # outcome; it is conservative if the account is isolated (loss would be capped at margin).
                    close(i, cm.market_fill(o[i], -s), "liquidation",
                          extra_liq_fee=spec.liq_fee * P.liq * P.qty * cs * cost_mult)
                else:
                    trig = o[i] if (gap and i > P.entry_i) else P.stop
                    close(i, cm.market_fill(trig, -s), "stop")
            elif hit_liq:
                close(i, P.liq, "liquidation", extra_liq_fee=spec.liq_fee * P.liq * P.qty * cs * cost_mult)
            elif hit_tp:
                if P.tp_frac < 1.0:
                    part = round_qty(P.qty * P.tp_frac, spec.qty_step)
                    eps = spec.qty_step * 1e-6                   # quantities are multiples of qty_step
                    if part >= spec.min_qty - eps and P.qty - part >= spec.min_qty - eps:
                        tp_px = P.tp
                        close(i, tp_px, "take_profit_partial", maker=True, qty=part)
                        P.qty = round(round(P.qty / spec.qty_step) * spec.qty_step, 12)   # snap the remainder
                        P.tp = np.nan; P.stop = P.entry          # remainder protected at break-even
                    else:
                        close(i, P.tp, "take_profit", maker=True)
                else:
                    close(i, P.tp, "take_profit", maker=True)
            if P is not None and max_hold_bars and i - P.entry_i >= max_hold_bars:
                exit_pending = "time_stop"
        # 4) mark to market, ratchet trailing stop, read the signal at this bar's close
        if P is not None:
            in_pos_bars += 1
            tr = s_trail[i]
            if np.isfinite(tr) and tr > 0:
                P.stop = max(P.stop, c[i] - tr) if P.side > 0 else min(P.stop, c[i] + tr)
        unreal = P.side * (c[i] - P.entry) * P.qty * cs if P is not None else 0.0
        eq[i] = equity_cash + unreal
        mu[i] = P.margin / eq[i] if P is not None and eq[i] > 0 else 0.0
        if i < n - 1 and not exit_pending:
            want = int(s_sig[i]); cur = P.side if P is not None else 0
            changed = i > 0 and want != int(s_sig[i - 1])   # a signal already on at window start is not entered
            if cur != 0 and want != cur:
                exit_pending = True
            if want != 0 and (cur == 0 or want != cur) and changed:
                off = s_lim[i]
                if np.isfinite(off) and off > 0:
                    ttl = int(s_ttl[i]) if np.isfinite(s_ttl[i]) and s_ttl[i] >= 1 else 1
                    pending = ("limit", want, s_stop[i], s_tp[i], s_tpf[i], s_trail[i], c[i] * (1 - want * off), i + ttl)
                else:
                    pending = ("market", want, s_stop[i], s_tp[i], s_tpf[i], s_trail[i], np.nan, i + 1)
            elif pending is not None and want != pending[1]:
                pending = None                                      # signal withdrawn: cancel resting order
    if P is not None:
        close(n - 1, cm.market_fill(c[-1], -P.side), "end_of_data")
        eq[-1] = equity_cash
    assumptions = {"fill": "next_bar_open_market | resting limit (trade-through)", "spread_bps": cm.spread_bps,
                   "slippage_bps": cm.slippage_bps, "taker_fee": cm.taker_fee, "maker_fee": cm.maker_fee,
                   "cost_mult": cost_mult, "leverage_cap": lev, "risk_per_trade": cfg.risk_per_trade,
                   "capital": cfg.capital, "participation": cfg.participation if use_participation else None,
                   "funding": funding_source, "financing": bool(spec.financing), "rollover": bool(spec.rollover),
                   "liquidation_fee": spec.liq_fee, "spec_version": spec.version,
                   "execution_model": "APPROXIMATION: modelled spread/slippage on OHLC bars (no historical order book)"}
    return BTResult(trades, pd.Series(eq, index=idx), pd.Series(mu, index=idx), rejected, assumptions,
                    funding_source, in_pos_bars / n if n else 0.0)


def rollover_fee(opening_price: float, units: float, rate: float, days: float) -> float:
    """BTCC published formula: opening price x number of lots x rollover rate x days held."""
    return abs(opening_price * units * rate * days)
