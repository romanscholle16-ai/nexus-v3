"""Portfolio construction: inverse-volatility weights across strategies in paper/qualified status,
computed per portfolio from each strategy's backtest daily returns (train+validation only).

Weights are stored apart from strategy definitions (settings key 'allocation_weights') so strategies
are never modified. The paper engine converts a weight into a risk multiplier clipped to [0.25, 1]:
allocation can only REDUCE per-trade risk below the 0.5% cap, never raise it."""
from __future__ import annotations
import json
import numpy as np
from sqlalchemy import select
from ..core.db import session, Strategy, Setting, audit, utcnow

KEY = "allocation_weights"


def compute() -> dict:
    from ..validation.context import load_ctx
    from ..validation.runner import run_window
    with session() as s:
        strats = [(x.id, x.portfolio, x.family, x.instrument, x.timeframe, json.loads(x.params))
                  for x in s.scalars(select(Strategy).where(Strategy.status.in_(["paper", "qualified"])))]
    vols: dict[str, dict[int, float]] = {"crypto": {}, "index": {}}
    for sid, pf, fam, inst, tf, params in strats:
        ctx = load_ctx(inst, tf)
        if ctx is None:
            continue
        res, _ = run_window(ctx, fam, params, "trainvalid")   # never the holdout
        daily = res.equity.resample("1D").last().dropna().pct_change().dropna()
        v = float(daily.std()) if len(daily) > 20 else float("nan")
        if np.isfinite(v) and v > 0:
            vols[pf][sid] = v
    weights = {}
    for pf, d in vols.items():
        if not d:
            continue
        inv = {k: 1.0 / v for k, v in d.items()}; tot = sum(inv.values())
        weights.update({str(k): round(x / tot, 6) for k, x in inv.items()})
    with session() as s:
        row = s.get(Setting, KEY)
        if row is None:
            s.add(Setting(key=KEY, value=json.dumps(weights)))
        else:
            row.value = json.dumps(weights); row.updated_at = utcnow()
    audit("portfolio_construction", "weights_updated", {"weights": weights})
    return {"weights": weights, "daily_vol": {pf: {str(k): v for k, v in d.items()} for pf, d in vols.items()}}


def weights() -> dict[int, float]:
    with session() as s:
        row = s.get(Setting, KEY)
    return {int(k): v for k, v in json.loads(row.value).items()} if row else {}
