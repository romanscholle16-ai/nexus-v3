"""Performance metrics on total account equity (never margin-based returns)."""
from __future__ import annotations
import numpy as np
import pandas as pd


def drawdown_stats(eq: pd.Series) -> dict:
    if eq.empty:
        return {"max_drawdown": 0.0, "avg_drawdown": 0.0, "max_recovery_days": 0.0}
    peak = eq.cummax()
    dd = 1 - eq / peak
    under = dd > 0
    # recovery: longest time from a peak to regaining it (or to end if never regained)
    grp = (~under).cumsum()
    longest = pd.Timedelta(0)
    for _, seg in eq[under].groupby(grp[under]):
        end = seg.index[-1]
        longest = max(longest, end - seg.index[0])
    episodes = dd[under].groupby(grp[under]).max()
    return {"max_drawdown": float(dd.max()), "avg_drawdown": float(episodes.mean()) if len(episodes) else 0.0,
            "max_recovery_days": longest.total_seconds() / 86400}


def compute_metrics(eq: pd.Series, trades: pd.DataFrame, start_capital: float, periods_per_year: float = 365,
                    margin_used: pd.Series | None = None, exposure: float | None = None) -> dict:
    m: dict = {"start_equity": start_capital}
    if eq.empty:
        return m | {"n_trades": 0}
    m["end_equity"] = float(eq.iloc[-1])
    m["net_profit"] = m["end_equity"] - start_capital
    m["total_return"] = m["end_equity"] / start_capital - 1
    daily = eq.resample("1D").last().dropna()
    dr = daily.pct_change().dropna()
    sd = dr.std()
    m["sharpe"] = float(dr.mean() / sd * np.sqrt(periods_per_year)) if sd and sd > 0 else 0.0
    dn = dr[dr < 0]
    dsd = np.sqrt((dn ** 2).mean()) if len(dn) else 0.0
    m["sortino"] = float(dr.mean() / dsd * np.sqrt(periods_per_year)) if dsd > 0 else 0.0
    monthly = pd.concat([pd.Series([start_capital], index=[eq.index[0] - pd.Timedelta(seconds=1)]),
                         eq.resample("ME").last().dropna()])
    mr = monthly.pct_change().dropna()
    m["months"] = int(len(mr))
    m["monthly_returns"] = {k.strftime("%Y-%m"): float(v) for k, v in mr.items()}
    m["avg_monthly_arith"] = float(mr.mean()) if len(mr) else 0.0
    m["avg_monthly_geo"] = float((1 + m["total_return"]) ** (1 / max(len(mr), 1)) - 1) if m["end_equity"] > 0 else -1.0
    m["median_monthly"] = float(mr.median()) if len(mr) else 0.0
    m["pct_profitable_months"] = float((mr > 0).mean()) if len(mr) else 0.0
    m.update(drawdown_stats(eq))
    n = len(trades)
    m["n_trades"] = int(n)
    span_weeks = max((eq.index[-1] - eq.index[0]).total_seconds() / (7 * 86400), 1e-9)
    m["trades_per_week"] = n / span_weeks
    if n:
        pnl = trades["net_pnl"]
        wins, losses = pnl[pnl > 0], pnl[pnl <= 0]
        m["gross_profit_total"] = float(trades["gross_pnl"].sum())
        m["costs_total"] = float((trades["fees"] + trades["funding"] + trades["financing"]).sum())
        m["fees_total"] = float(trades["fees"].sum()); m["funding_total"] = float(trades["funding"].sum())
        m["financing_total"] = float(trades["financing"].sum())
        m["win_rate"] = float(len(wins) / n)
        m["profit_factor"] = float(wins.sum() / -losses.sum()) if losses.sum() < 0 else (float("inf") if len(wins) else 0.0)
        m["expectancy"] = float(pnl.mean())
        m["expectancy_r"] = float((pnl / trades["risk_amount"].replace(0, np.nan)).mean())
        m["avg_winner"] = float(wins.mean()) if len(wins) else 0.0
        m["avg_loser"] = float(losses.mean()) if len(losses) else 0.0
        m["avg_bars_held"] = float(trades["bars"].mean())
        streak = best = 0
        for x in pnl:
            streak = streak + 1 if x <= 0 else 0
            best = max(best, streak)
        m["max_consecutive_losses"] = int(best)
        extra = trades["liq_fee"].sum() if "liq_fee" in trades else 0.0
        extra += trades["rollover"].sum() if "rollover" in trades else 0.0
        m["costs_total"] = float(m["costs_total"] + extra)
        m["liquidation_fees_total"] = float(trades["liq_fee"].sum()) if "liq_fee" in trades else 0.0
        m["rollover_total"] = float(trades["rollover"].sum()) if "rollover" in trades else 0.0
        m["liquidations"] = int((trades["exit_reason"] == "liquidation").sum())
        m["gross_return"] = m["gross_profit_total"] / start_capital      # before ALL costs
        m["net_return"] = float(pnl.sum()) / start_capital               # after all costs
    else:
        m.update({"win_rate": 0.0, "profit_factor": 0.0, "expectancy": 0.0, "expectancy_r": 0.0})
    if exposure is not None:
        m["exposure"] = float(exposure)        # fraction of bars with an open position
    if margin_used is not None and len(margin_used):
        m["capital_utilization"] = float(margin_used.mean())
    return m


def periods_per_year(portfolio: str) -> float:
    return 365.0 if portfolio == "crypto" else 252.0


def json_safe(d):
    if isinstance(d, dict):
        return {k: json_safe(v) for k, v in d.items()}
    if isinstance(d, (list, tuple)):
        return [json_safe(v) for v in d]
    if isinstance(d, float) and not np.isfinite(d):
        return None if np.isnan(d) else (1e9 if d > 0 else -1e9)
    if isinstance(d, (np.floating, np.integer)):
        return json_safe(d.item())
    return d
