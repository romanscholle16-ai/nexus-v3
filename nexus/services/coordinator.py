"""Research coordinator: turns the research history into a prioritised plan and enqueues the work.

Score per (family, instrument, timeframe) combination, all derived from recorded results:
  * evidence   - Beta(1+passes, 1+fails) posterior mean of the stage-1 pass rate for the combination,
                 shrunk towards the family's pass rate (graveyard failures lower it);
  * failure mode - combinations whose graveyard entries are dominated by "too few trades" on a
                 timeframe are de-prioritised (the market/timeframe cannot produce enough samples);
  * regime fit - trend-following families get a bonus where the market is currently trending,
                 mean-reversion families where it is ranging (current label from market_analysis);
  * coverage   - an exploration bonus 1/sqrt(1+n) so untested directions are never starved.
The plan does not change qualification thresholds or risk; it only orders which experiments run."""
from __future__ import annotations
import math, random
from collections import defaultdict
from sqlalchemy import select
from ..core.db import session, Experiment, Graveyard, Strategy, get_settings, audit
from ..data import store
from ..strategies.families import FAMILIES
from . import queue, market

TREND = {"ema_trend", "donchian_breakout", "squeeze_breakout", "ts_momentum", "opening_range", "mtf_pullback",
         "volume_breakout", "rsi_pullback"}
REVERSION = {"bollinger_reversion", "zscore_reversion"}


def _regime_mult(family: str, label: str | None) -> float:
    if not label or label == "unknown":
        return 1.0
    trending = label.startswith("trend")
    if family in TREND:
        return 1.25 if trending else 0.85
    if family in REVERSION:
        return 1.25 if not trending else 0.85
    return 1.0


def plan(limit: int = 12) -> list[dict]:
    from ..discovery.explorer import allowed_tfs, seed_hypotheses
    seed_hypotheses()
    st = get_settings()
    with session() as s:
        exps = [(e.family, e.instrument, e.timeframe, e.status) for e in s.scalars(select(Experiment))]
        graves = [(g.family, g.instrument, g.timeframe, g.reason) for g in s.scalars(select(Graveyard).where(Graveyard.failed_stage == 1))]
    n = defaultdict(int); p = defaultdict(int); fam_n = defaultdict(int); fam_p = defaultdict(int)
    for f, i, tf, status in exps:
        n[(f, i, tf)] += 1; fam_n[f] += 1
        ok = status != "rejected"
        p[(f, i, tf)] += ok; fam_p[f] += ok
    few = defaultdict(int)
    for f, i, tf, reason in graves:
        if "too few" in reason:
            few[(f, i, tf)] += 1
    regimes = market.current()
    rows = []
    for fam in FAMILIES.values():
        for pf in ("crypto", "index"):
            if pf not in fam.markets:
                continue
            for inst in st["markets"][pf]:
                for tf in allowed_tfs(fam.name, pf):
                    if store.latest_clean(inst, tf) is None:
                        continue
                    k = (fam.name, inst, tf)
                    prior = (1 + fam_p[fam.name]) / (2 + fam_n[fam.name])
                    evidence = (prior * 4 + p[k]) / (4 + n[k])
                    few_pen = 1.0 / (1.0 + few[k]) if n[k] else 1.0
                    label = regimes.get((inst, "4h")) or regimes.get((inst, "1d"))
                    score = evidence * few_pen * _regime_mult(fam.name, label) * (1.0 + 1.0 / math.sqrt(1 + n[k]))
                    rows.append({"family": fam.name, "portfolio": pf, "instrument": inst, "timeframe": tf,
                                 "score": round(score, 4), "n_experiments": n[k], "n_passed": p[k],
                                 "too_few_trades_failures": few[k], "regime": label or "unknown"})
    rows.sort(key=lambda r: -r["score"])
    return rows[:limit]


def coordinate(n_experiments: int | None = None) -> dict:
    """Enqueue the top-ranked experiments plus validation of every pending candidate."""
    st = get_settings()
    n = n_experiments or st["research"]["experiments_per_cycle"]
    top = plan(limit=10_000)
    rng = random.Random()
    # diversify: at most ceil(n/3) experiments per family and 2 per (family, instrument) per cycle,
    # drawn with mild randomisation from the ranked list
    cap_f, cap_fi = max(1, -(-n // 3)), 2
    per_f: dict = {}; per_fi: dict = {}; chosen = []
    pool = top[: max(n * 6, 30)]
    rng.shuffle(pool); pool.sort(key=lambda r: -r["score"] * rng.uniform(0.85, 1.15))
    for r in pool:
        f, fi = r["family"], (r["family"], r["instrument"])
        if per_f.get(f, 0) >= cap_f or per_fi.get(fi, 0) >= cap_fi:
            continue
        chosen.append(r); per_f[f] = per_f.get(f, 0) + 1; per_fi[fi] = per_fi.get(fi, 0) + 1
        if len(chosen) >= n:
            break
    queued = []
    for r in chosen:
        tid = queue.enqueue("discovery", "experiment", {"family": r["family"], "instrument": r["instrument"], "tf": r["timeframe"]},
                            dedup_key=f"exp:{r['family']}:{r['instrument']}:{r['timeframe']}", priority=r["score"])
        if tid:
            queued.append(tid)
    with session() as s:
        cands = [x.id for x in s.scalars(select(Strategy).where(Strategy.status == "candidate"))]
    for sid in cands:
        queue.enqueue("development", "validate", {"strategy_id": sid}, dedup_key=f"validate:{sid}", priority=5.0)
    audit("research_coordinator", "plan_enqueued", {"experiments": len(queued), "validations": len(cands),
                                                    "top": chosen[:3]})
    return {"experiments_queued": len(queued), "validations_queued": len(cands), "plan": chosen}


def run_experiment(family: str, instrument: str, tf: str, tries: int = 20, log=print) -> dict:
    """Task handler: one NEW (untested) parameter set for this combination on train data."""
    from ..discovery.explorer import evaluate, _tested
    from ..validation.context import fingerprint
    pf = "index" if instrument in get_settings()["markets"]["index"] else "crypto"
    rng = random.Random()
    grid = FAMILIES[family].grid
    for _ in range(tries):
        params = {k: rng.choice(v) for k, v in grid.items()}
        pp = dict(params)
        if pf == "index" and family == "opening_range":
            pp["session_tz"] = "America/New_York"
        if _tested(fingerprint(family, instrument, tf, pp)):
            continue
        sid = evaluate(family, instrument, tf, params, f"{family}:{pf}", log=log)
        return {"tested": True, "candidate": sid}
    return {"tested": False, "reason": "no untested parameter set found in grid sample"}
