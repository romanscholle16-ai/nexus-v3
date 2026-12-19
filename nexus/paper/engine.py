"""Continuous paper trading on real-time market data (simulated fills only - never real orders).

Live feed: OKX public REST (best bid/ask, 20-level order book, confirmed candles, funding) used
as the real-time PROXY for BTCC perpetuals because BTCC endpoints are not reachable. Every fill is
stored with simulated=True and the bid/ask observed at decision time.

Fill model: market orders walk the real order book levels (partial fill when depth is exhausted),
plus a latency drift estimate; take-profits are resting limits filled only when the touch trades
through; protective stops trigger on the bid (long) / ask (short) and fill through the book.
"""
from __future__ import annotations
import datetime as dt, json, math, time
import numpy as np
import pandas as pd
from sqlalchemy import select
from ..core.config import LIVE_TRADING_ENABLED
from ..core.db import (session, Strategy, PaperAccount, PaperOrder, PaperPosition, PaperSignal, EquitySnapshot,
                       Quote, get_settings, audit, utcnow)
from ..data import sources as S
from ..features.indicators import regime, realized_vol
from ..strategies.families import signals
from ..specs.specs import get_spec
from ..backtest.costs import CostModel, funding_payment
from ..risk.risk import size_position, limit_breaches, portfolio_gate, risk_multiplier

assert not LIVE_TRADING_ENABLED, "live trading is not supported"
_bars: dict = {}       # (symbol, tf) -> DataFrame cache of confirmed candles
_bars_ts: dict = {}


def ensure_accounts():
    st = get_settings()
    with session() as s:
        for pf, frac in st["account"]["allocation"].items():
            if s.get(PaperAccount, pf) is None:
                cap = st["account"]["starting_balance"] * frac
                s.add(PaperAccount(portfolio=pf, starting_balance=cap, cash=cap, peak_equity=cap))


def live_bars(symbol: str, tf: str) -> pd.DataFrame:
    key = (symbol, tf)
    tf_s = S.TF_MS[tf] / 1000
    if key in _bars and time.time() - _bars_ts[key] < min(tf_s / 4, 60):
        return _bars[key]
    if key not in _bars:
        rows = S.okx_candles_deep(symbol, tf, 1000)
    else:
        rows = S.okx_candles(symbol, tf, 100)
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
    df.index = pd.to_datetime(df.pop("ts"), unit="ms"); df.index.name = "ts"
    if key in _bars:
        df = pd.concat([_bars[key], df]); df = df[~df.index.duplicated(keep="last")].sort_index().iloc[-1500:]
    _bars[key] = df; _bars_ts[key] = time.time()
    return df


def walk_book(levels: list[tuple[float, float]], qty: float) -> tuple[float, float]:
    """Average fill price and filled qty walking real book levels."""
    filled = cost = 0.0
    for px, sz in levels:
        take = min(sz, qty - filled)
        if take <= 0:
            break
        filled += take; cost += take * px
    return (cost / filled if filled > 0 else float("nan")), filled


def latency_drift(price: float, vol_1m: float, latency_ms: float) -> float:
    """Expected adverse move during order latency (1-sigma), as a price amount."""
    return price * vol_1m * math.sqrt(max(latency_ms, 0) / 60000.0)


def _equity(s, pf: str, quotes: dict) -> tuple[float, float, float]:
    acc = s.get(PaperAccount, pf)
    unreal = open_risk = margin = 0.0
    for p in s.scalars(select(PaperPosition).where(PaperPosition.portfolio == pf, PaperPosition.is_open == True)):
        q = quotes.get(p.instrument)
        if q:
            mark = q["bid"] if p.side > 0 else q["ask"]
            unreal += p.side * (mark - p.entry_price) * p.qty * get_spec(p.instrument).contract_size
        open_risk += p.risk_amount; margin += p.margin
    return acc.cash + unreal, open_risk, margin


def _top(book: dict) -> dict:
    return {"bid": book["bids"][0][0], "ask": book["asks"][0][0]}


def _close(s, p: PaperPosition, price: float, reason: str, maker: bool, quote: dict):
    spec = get_spec(p.instrument); cm = CostModel.from_spec(spec, "1m")
    fee = cm.fee(price * p.qty * spec.contract_size, maker=maker)
    gross = p.side * (price - p.entry_price) * p.qty * spec.contract_size
    acc = s.get(PaperAccount, p.portfolio)
    acc.cash += gross - fee
    p.fees_paid += fee; p.is_open = False; p.exit_price = price; p.closed_at = utcnow()
    p.pnl_net = gross - p.fees_paid - p.carry_paid
    s.add(PaperOrder(strategy_id=p.strategy_id, portfolio=p.portfolio, instrument=p.instrument, side=-p.side, qty=p.qty,
                     order_type="limit" if maker else "market", intent="close", expected_price=price, fill_price=price,
                     filled_qty=p.qty, bid=quote["bid"], ask=quote["ask"], fee=fee, status="filled", reason=reason))


def tick(log=print) -> dict:
    """One paper-trading cycle. Safe to call repeatedly; idempotent per bar via PaperSignal uniqueness."""
    from ..data.sources import flush_health
    flush_health()            # persist source health outside any open transaction
    st = get_settings()
    if st["system"]["paused"] or not st["paper"]["enabled"]:
        return {"skipped": "paused"}
    ensure_accounts()
    lat = st["paper"]["latency_ms"]
    with session() as s:
        strats = list(s.scalars(select(Strategy).where(Strategy.status.in_(["paper", "qualified"]),
                                                       Strategy.portfolio == "crypto")))
    quotes, books = {}, {}
    for sym in st["markets"]["crypto"]:
        try:
            q = S.okx_ticker(sym); q["funding"] = S.okx_funding(sym); quotes[sym] = q
            df1 = live_bars(sym, "1h")
            reg = regime(df1).iloc[-1]; vol = float(realized_vol(df1["close"], 24).iloc[-1])
            with session() as s:
                row = s.get(Quote, sym) or Quote(instrument=sym, source="okx")
                row.bid, row.ask, row.last, row.funding_rate = q["bid"], q["ask"], q["last"], q["funding"]
                row.regime, row.volatility, row.ts, row.source = reg, vol, utcnow(), "okx (proxy for BTCC)"
                s.merge(row)
        except Exception as e:
            log(f"[paper] quote {sym} failed: {e}")
    for sym in st["markets"]["index"]:
        try:
            yq = S.yahoo_quote(sym)
            with session() as s:
                row = s.get(Quote, sym) or Quote(instrument=sym, source="yahoo")
                row.bid = row.ask = None; row.last = yq["last"]; row.ts = utcnow(); row.source = "yahoo cash index (no bid/ask)"
                s.merge(row)
        except Exception as e:
            log(f"[paper] index quote {sym} failed: {e}")
    events = {"fills": 0, "signals": 0, "rejections": 0}
    now = utcnow()
    with session() as s:
        # 1) protective exits, liquidation and funding on open positions
        for p in list(s.scalars(select(PaperPosition).where(PaperPosition.is_open == True))):
            q = quotes.get(p.instrument)
            if not q:
                continue
            spec = get_spec(p.instrument)
            # charge EVERY settlement (00/08/16 UTC) since the last one charged, incl. downtime
            t = max(p.last_carry_ts, p.opened_at).replace(minute=0, second=0, microsecond=0)
            t = t.replace(hour=(t.hour // 8) * 8) + dt.timedelta(hours=8)
            hist = None
            while t <= now:
                if hist is None:
                    try:
                        hist = S.okx_funding_history(p.instrument)
                    except Exception:
                        hist = {}
                ms = int(t.replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
                rate = hist.get(ms, q.get("funding"))   # settled rate if published, else current rate
                if rate is not None:
                    pay = funding_payment(p.side, p.qty, spec.contract_size, q["last"], rate)
                    p.carry_paid += pay; s.get(PaperAccount, p.portfolio).cash -= pay
                p.last_carry_ts = t
                t += dt.timedelta(hours=8)
            trig = q["bid"] if p.side > 0 else q["ask"]
            if (p.side > 0 and trig <= p.stop_price) or (p.side < 0 and trig >= p.stop_price):
                book = books.get(p.instrument) or S.okx_book(p.instrument); books[p.instrument] = book
                px, filled = walk_book(book["bids"] if p.side > 0 else book["asks"], p.qty)
                px = px if filled >= p.qty else trig * (1 - p.side * 0.001)   # thin book: conservative 10 bps
                _close(s, p, px, "stop", False, _top(book)); events["fills"] += 1
            elif p.take_profit and ((p.side > 0 and q["bid"] > p.take_profit) or (p.side < 0 and q["ask"] < p.take_profit)):
                _close(s, p, p.take_profit, "take_profit", True, q); events["fills"] += 1
    # 1b) flatten positions of strategies that were suspended/rejected (never leave them unmanaged)
    with session() as s:
        live_ids = {x.id for x in strats}
        for p in list(s.scalars(select(PaperPosition).where(PaperPosition.is_open == True))):
            q = quotes.get(p.instrument)
            if p.strategy_id in live_ids or not q:
                continue
            book = books.get(p.instrument) or S.okx_book(p.instrument); books[p.instrument] = book
            px, filled = walk_book(book["bids"] if p.side > 0 else book["asks"], p.qty)
            px = px if filled >= p.qty else (q["bid"] if p.side > 0 else q["ask"]) * (1 - p.side * 0.001)
            _close(s, p, px, "strategy_suspended", False, _top(book)); events["fills"] += 1
    # 2) new bar signals
    from ..services.allocation import weights as _alloc_weights
    alloc_w = _alloc_weights()
    for stg in strats:
        q = quotes.get(stg.instrument)
        if not q:
            continue
        try:
            df = live_bars(stg.instrument, stg.timeframe)
            params = json.loads(stg.params)
            sig = signals(stg.family, df, params)
        except Exception as e:
            log(f"[paper] signal error {stg.id}: {e}"); continue
        bar_ts = sig.index[-1].to_pydatetime()
        want, prev = int(sig["signal"].iloc[-1]), int(sig["signal"].iloc[-2])
        with session() as s:
            if s.scalars(select(PaperSignal).where(PaperSignal.strategy_id == stg.id, PaperSignal.bar_ts == bar_ts)).first():
                continue
            pos = s.scalars(select(PaperPosition).where(PaperPosition.strategy_id == stg.id, PaperPosition.is_open == True)).first()
            cur = pos.side if pos else 0
            action = "hold"
            acc = s.get(PaperAccount, stg.portfolio)
            spec = get_spec(stg.instrument); cm = CostModel.from_spec(spec, stg.timeframe)
            if pos and want != cur:
                book = books.get(stg.instrument) or S.okx_book(stg.instrument); books[stg.instrument] = book
                px, filled = walk_book(book["bids"] if cur > 0 else book["asks"], pos.qty)
                px = px if filled >= pos.qty else (q["bid"] if cur > 0 else q["ask"]) * (1 - cur * 0.001)
                _close(s, pos, px, "signal", False, _top(book)); action = "exit"; events["fills"] += 1
                pos = None
            if pos is None and want != 0 and want != prev:
                eq, open_risk, margin = _equity(s, stg.portfolio, quotes)
                breaches = limit_breaches(eq, acc.peak_equity, _period_start(s, stg.portfolio, "day", eq),
                                          _period_start(s, stg.portfolio, "week", eq), st["risk"])
                stop_dist = float(sig["stop_dist"].iloc[-1]); tpd = sig["tp_dist"].iloc[-1]
                ref = q["ask"] if want > 0 else q["bid"]
                reason = ""
                if acc.suspended or breaches:
                    reason = f"risk limits: {breaches or acc.suspend_reason}"
                sz = None
                alloc = alloc_w.get(stg.id)
                n_live = len(strats)
                trade_risk = st["risk"]["max_trade_risk"] * risk_multiplier(alloc, n_live)
                if not reason:
                    opens = [{"instrument": x.instrument, "side": x.side, "risk": x.risk_amount}
                             for x in s.scalars(select(PaperPosition).where(PaperPosition.portfolio == stg.portfolio,
                                                                            PaperPosition.is_open == True))]
                    reason = portfolio_gate(opens, {"instrument": stg.instrument, "side": want, "risk": eq * trade_risk},
                                            eq, st["risk"], _correlations())
                if not reason:
                    sz = size_position(eq, trade_risk, ref, stop_dist, want, spec, cm, 10.0,
                                       st["risk"]["max_margin_utilization"], open_risk, st["risk"]["max_open_risk"], margin)
                    if not sz.ok:
                        reason = sz.reason
                expected = float(df["close"].iloc[-1])
                if reason:
                    s.add(PaperOrder(strategy_id=stg.id, portfolio=stg.portfolio, instrument=stg.instrument, side=want,
                                     qty=0, order_type="market", intent="open", expected_price=expected, bid=q["bid"],
                                     ask=q["ask"], status="rejected", reason=reason))
                    action = "rejected"; events["rejections"] += 1
                    audit("risk", "entry_rejected", {"strategy": stg.id, "instrument": stg.instrument, "side": want, "reason": reason})
                else:
                    book = books.get(stg.instrument) or S.okx_book(stg.instrument); books[stg.instrument] = book
                    px, filled = walk_book(book["asks"] if want > 0 else book["bids"], sz.qty)
                    vol1m = float(realized_vol(live_bars(stg.instrument, "1h")["close"], 24).iloc[-1]) / math.sqrt(60)
                    px = px + want * latency_drift(px, vol1m, lat)
                    from ..backtest.costs import round_qty
                    filled = round_qty(filled, spec.qty_step)
                    status = "filled" if filled >= sz.qty else ("partial" if filled >= spec.min_qty else "unfilled")
                    fee = cm.fee(px * filled * spec.contract_size) if filled >= spec.min_qty else 0.0
                    # record the bid/ask of the SAME book snapshot the order was filled against
                    s.add(PaperOrder(strategy_id=stg.id, portfolio=stg.portfolio, instrument=stg.instrument, side=want,
                                     qty=sz.qty, order_type="market", intent="open", expected_price=expected,
                                     fill_price=px if status != "unfilled" else None, filled_qty=filled if status != "unfilled" else 0,
                                     bid=book["bids"][0][0], ask=book["asks"][0][0], fee=fee, status=status,
                                     reason=f"walked {len(book['asks'])}-level book; latency {lat}ms"))
                    if status != "unfilled":
                        acc.cash -= fee
                        s.add(PaperPosition(strategy_id=stg.id, portfolio=stg.portfolio, instrument=stg.instrument,
                                            side=want, qty=filled, entry_price=px, stop_price=px - want * stop_dist,
                                            take_profit=(px + want * float(tpd)) if pd.notna(tpd) and tpd > 0 else None,
                                            risk_amount=filled * spec.contract_size * stop_dist,
                                            margin=px * filled * spec.contract_size / sz.leverage, fees_paid=fee,
                                            last_carry_ts=now))
                        action = "enter"; events["fills"] += 1
            s.add(PaperSignal(strategy_id=stg.id, bar_ts=bar_ts, signal=want, action=action))
            events["signals"] += 1
    # 3) equity snapshots + drawdown suspension per portfolio
    with session() as s:
        for acc in s.scalars(select(PaperAccount)):
            eq, open_risk, margin = _equity(s, acc.portfolio, quotes)
            acc.peak_equity = max(acc.peak_equity, eq)
            if (acc.peak_equity - eq) / acc.peak_equity >= st["risk"]["max_drawdown_suspend"] and not acc.suspended:
                acc.suspended = True; acc.suspend_reason = f"drawdown >= {st['risk']['max_drawdown_suspend']:.0%}"
                audit("risk", "portfolio_suspended", {"portfolio": acc.portfolio, "equity": eq})
            s.add(EquitySnapshot(portfolio=acc.portfolio, equity=eq, cash=acc.cash, open_risk=open_risk, margin_used=margin))
    return events


_corr_cache = {"t": 0.0, "v": None}


def _correlations() -> dict:
    """90-day daily return correlation of crypto markets from live candles (refreshed hourly)."""
    if _corr_cache["v"] is not None and time.time() - _corr_cache["t"] < 3600:
        return _corr_cache["v"]
    try:
        st = get_settings(); rets = {}
        for sym in st["markets"]["crypto"]:
            rets[sym] = live_bars(sym, "1d")["close"].pct_change().iloc[-90:]
        c = pd.DataFrame(rets).dropna().corr()
        v = {k: dict(row) for k, row in c.to_dict().items()}
    except Exception:
        v = {}
    _corr_cache.update(t=time.time(), v=v)
    return v


def _period_start(s, pf: str, period: str, default: float) -> float:
    now = utcnow()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "week":
        start -= dt.timedelta(days=start.weekday())
    row = s.scalars(select(EquitySnapshot).where(EquitySnapshot.portfolio == pf, EquitySnapshot.ts >= start)
                    .order_by(EquitySnapshot.ts)).first()
    return row.equity if row else default
