"""Run a strategy on a context window. Signals are computed on the full causal history up to the
window end, so indicators are warmed up without using any bar after the window."""
from __future__ import annotations
import numpy as np
import pandas as pd
from ..strategies.families import signals
from ..backtest.engine import run_backtest, BTResult
from ..backtest.metrics import compute_metrics, periods_per_year
from .context import Ctx


def run_window(ctx: Ctx, family: str, params: dict, part: str = "train", cost_mult: float = 1.0,
               start=None, end=None) -> tuple[BTResult, dict]:
    s, e = (start, end) if start is not None else ctx.window(part)
    last = ctx.df.index[-1]
    # half-open window [s, e) except when it ends at the last available bar
    w = ctx.df.loc[s:e]
    if e != last:
        w = w[w.index < e]
    hist = ctx.df.loc[:w.index[-1]] if len(w) else ctx.df.iloc[:0]
    sig = signals(family, hist, params) if len(w) else None
    if len(w) < 50:
        empty = pd.Series([ctx.cfg.capital], index=[s])
        return BTResult([], empty, empty * 0, {}, {}), {"n_trades": 0, "total_return": 0.0, "note": "window too short"}
    res = run_backtest(w, sig.loc[w.index], ctx.spec, ctx.tf, ctx.cfg, funding=ctx.funding,
                       cost_mult=cost_mult, regimes=ctx.regimes)
    m = compute_metrics(res.equity, res.trades_df(), ctx.cfg.capital, periods_per_year(ctx.portfolio), res.margin_used, res.exposure)
    dr = res.equity.resample("1D").last().dropna().pct_change().dropna()
    m["sr_daily"] = float(dr.mean() / dr.std()) if len(dr) > 2 and dr.std() > 0 else 0.0
    m["rejected_orders"] = res.rejected
    return res, m
