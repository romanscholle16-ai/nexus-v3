"""Portfolio construction and combined-account validation.

Strategies are first backtested individually; their trades are then replayed through ONE account
with account-wide limits (open risk, daily/weekly loss halts, drawdown suspension), re-scaling each
trade's R-multiple to the risk budget available at that moment. Correlations, exposure overlap and
risk concentration are reported. A set of individually good strategies is NOT assumed good together.
"""
from __future__ import annotations
import json
import numpy as np
import pandas as pd
from sqlalchemy import select
from ..core.db import session, Strategy, get_settings
from ..backtest.metrics import compute_metrics, json_safe, drawdown_stats
from ..validation.context import load_ctx
from ..validation.runner import run_window


def _strategy_trades(st: Strategy):
    ctx = load_ctx(st.instrument, st.timeframe)
    if ctx is None:
        return None, None
    res, _ = run_window(ctx, st.family, json.loads(st.params), "all")
    t = res.trades_df()
    t["strategy_id"] = st.id; t["instrument"] = st.instrument
    daily = res.equity.resample("1D").last().dropna().pct_change().dropna().rename(st.id)
    return t, daily


def replay(trades: pd.DataFrame, capital: float, limits: dict, corr: dict | None = None) -> dict:
    """Event replay of entry/exit through a single account with account-wide risk limits."""
    if trades.empty:
        return {"equity": pd.Series(dtype=float), "accepted": 0, "skipped": {}}
    ev = []
    for i, t in trades.iterrows():
        ev.append((t.entry_ts, 1, i)); ev.append((t.exit_ts, 0, i))
    ev.sort(key=lambda x: (x[0], x[1]))   # exits before entries at the same timestamp
    eq = capital; peak = capital; open_ = {}; curve = [(trades.entry_ts.min(), capital)]
    skipped = {"open_risk": 0, "daily_loss": 0, "weekly_loss": 0, "drawdown": 0}
    day_key = week_key = None; day_start = week_start = capital; suspended = False
    for ts, kind, i in ev:
        dk, wk = ts.date(), (ts.isocalendar().year, ts.isocalendar().week)
        if dk != day_key:
            day_key, day_start = dk, eq
        if wk != week_key:
            week_key, week_start = wk, eq
        t = trades.loc[i]
        if kind == 1:
            if suspended:
                skipped["drawdown"] += 1; continue
            if (day_start - eq) / day_start >= limits["max_daily_loss"]:
                skipped["daily_loss"] += 1; continue
            if (week_start - eq) / week_start >= limits["max_weekly_loss"]:
                skipped["weekly_loss"] += 1; continue
            risk = eq * limits["max_trade_risk"] * float(t.get("risk_mult", 1.0) if hasattr(t, "get") else 1.0)
            from ..risk.risk import portfolio_gate
            opens = [{"instrument": trades.loc[j].get("instrument", f"x{j}"), "side": int(trades.loc[j].get("side", 1)),
                      "risk": r_} for j, r_ in open_.items()]
            why = portfolio_gate(opens, {"instrument": t.get("instrument", f"x{i}"), "side": int(t.get("side", 1)), "risk": risk},
                                 eq, {**limits, "max_positions": limits.get("max_positions", 10 ** 6)}, corr)
            if why:
                key = "open_risk" if "open risk" in why else ("concentration" if ("cluster" in why or "concentration" in why or "already" in why) else "max_positions")
                skipped[key] = skipped.get(key, 0) + 1; continue
            open_[i] = risk
        elif i in open_:
            risk = open_.pop(i)
            r = t.net_pnl / t.risk_amount if t.risk_amount > 0 else 0.0
            eq += r * risk
            peak = max(peak, eq)
            curve.append((ts, eq))
            if (peak - eq) / peak >= limits["max_drawdown_suspend"]:
                suspended = True
    s = pd.Series([v for _, v in curve], index=pd.DatetimeIndex([k for k, _ in curve]))
    s = s.groupby(level=0).last()
    return {"equity": s, "accepted": int(len(trades) - sum(skipped.values())), "skipped": skipped,
            "suspended": suspended}


def portfolio_report(portfolio: str | None = None, statuses=("paper", "qualified")) -> dict:
    st_ = get_settings()
    with session() as s:
        q = select(Strategy).where(Strategy.status.in_(statuses))
        if portfolio:
            q = q.where(Strategy.portfolio == portfolio)
        strats = list(s.scalars(q))
    if not strats:
        return {"portfolio": portfolio or "combined", "strategies": [], "note": "no strategies in paper/qualified status yet"}
    alloc = st_["account"]["allocation"]
    capital = st_["account"]["starting_balance"] * (alloc[portfolio] if portfolio else 1.0)
    all_t, dailies = [], []
    for st in strats:
        t, d = _strategy_trades(st)
        if t is not None and len(t):
            all_t.append(t); dailies.append(d)
    if not all_t:
        return {"portfolio": portfolio or "combined", "strategies": [s.id for s in strats], "note": "no trades"}
    trades = pd.concat(all_t, ignore_index=True)
    rp = replay(trades, capital, st_["risk"])
    eq = rp["equity"]
    m = compute_metrics(eq.resample("1D").last().ffill() if len(eq) > 1 else eq, pd.DataFrame(), capital)
    m["n_trades_accepted"] = rp["accepted"]
    corr = pd.concat(dailies, axis=1).fillna(0).corr() if len(dailies) > 1 else pd.DataFrame()
    # exposure overlap: fraction of time with >= 2 strategies simultaneously in a position
    iv = [(t.entry_ts, t.exit_ts) for t in trades.itertuples()]
    pts = sorted([(a, 1) for a, _ in iv] + [(b, -1) for _, b in iv])
    cur, last, overl, tot = 0, None, pd.Timedelta(0), pd.Timedelta(0)
    for ts, d in pts:
        if last is not None and cur > 0:
            tot += ts - last
            if cur >= 2:
                overl += ts - last
        cur += d; last = ts
    risk_conc = trades.groupby("instrument")["risk_amount"].sum()
    risk_conc = (risk_conc / risk_conc.sum()).to_dict()
    return json_safe({"portfolio": portfolio or "combined", "capital": capital, "strategies": [s.id for s in strats],
                      "metrics": m, "skipped": rp["skipped"], "suspended": rp.get("suspended", False),
                      "correlation": {str(k): {str(kk): vv for kk, vv in v.items()} for k, v in corr.to_dict().items()},
                      "exposure_overlap": (overl / tot) if tot > pd.Timedelta(0) else 0.0,
                      "risk_concentration": risk_conc,
                      "equity_curve": [[str(k), float(v)] for k, v in eq.items()][-2000:]})


def market_correlation(instruments: list[str], tf: str = "1d") -> dict:
    rets = {}
    for i in instruments:
        ctx = load_ctx(i, tf)
        if ctx is not None:
            rets[i] = ctx.df["close"].pct_change().iloc[-365:]
    if len(rets) < 2:
        return {}
    c = pd.DataFrame(rets).dropna().corr()
    return json_safe({k: dict(v) for k, v in c.to_dict().items()})
