"""Hypothesis-driven strategy discovery and evolutionary improvement.

* Every experiment belongs to a hypothesis (family x market) and runs on TRAIN data only.
* Hypothesis selection is a Beta-Bernoulli bandit on the stage-1 pass rate, so research effort
  flows to promising directions while every hypothesis keeps some exploration.
* Parameters come from a bounded grid; already-tested fingerprints (incl. the graveyard) are skipped,
  so the experiment registry is an exact count of trials for multiple-testing correction.
* Evolution: GA (selection, uniform crossover, one-step mutation) over the same grid, fitness on
  TRAIN only (holdout is never visible); children are new immutable strategies with parent_id.
"""
from __future__ import annotations
import json, random
import numpy as np
from sqlalchemy import select, func
from ..core.db import session, Experiment, Hypothesis, Strategy, Graveyard, get_settings, audit
from ..backtest.metrics import json_safe
from ..strategies.families import FAMILIES, STYLE_TFS, style_for, neighbors
from ..validation.context import load_ctx, fingerprint
from ..validation.runner import run_window
from ..validation.pipeline import screen
from ..data.pipeline import INDEX_TFS


def seed_hypotheses():
    st = get_settings()
    with session() as s:
        for fam in FAMILIES.values():
            for pf in ("crypto", "index"):
                if pf not in fam.markets:
                    continue
                hid = f"{fam.name}:{pf}"
                if s.get(Hypothesis, hid) is None:
                    s.add(Hypothesis(id=hid, family=fam.name, statement=f"[{pf}] {fam.hypothesis}"))


def allowed_tfs(family: str, portfolio: str) -> list[str]:
    st = get_settings()
    tfs = sorted({tf for sty in FAMILIES[family].styles for tf in STYLE_TFS[sty]})
    tfs = [t for t in tfs if t in st["timeframes"]]
    if portfolio == "index":
        tfs = [t for t in tfs if t in INDEX_TFS]
    return tfs


def pick_hypothesis(rng: random.Random) -> Hypothesis:
    with session() as s:
        hs = list(s.scalars(select(Hypothesis)))
    draws = [(rng.betavariate(1 + h.n_passed_stage1, 1 + h.n_experiments - h.n_passed_stage1) * h.priority, h) for h in hs]
    return max(draws, key=lambda x: x[0])[1]


def _tested(fp: str) -> bool:
    with session() as s:
        return bool(s.scalar(select(func.count()).select_from(Experiment).where(Experiment.fingerprint == fp))) or \
               bool(s.scalar(select(func.count()).select_from(Graveyard).where(Graveyard.fingerprint == fp)))


def evaluate(family: str, instrument: str, tf: str, params: dict, hypothesis_id: str, origin: str = "explore",
             parent_id: int | None = None, log=print) -> int | None:
    """Run one experiment on train data, record it, create a candidate if stage 1 passes."""
    ctx = load_ctx(instrument, tf)
    if ctx is None:
        return None
    p = dict(params)
    if ctx.portfolio == "index" and family == "opening_range":
        p["session_tz"] = "America/New_York"
    fp = fingerprint(family, instrument, tf, p)
    if _tested(fp):
        return None
    res, m = run_window(ctx, family, p, "train")
    q = get_settings()["qualification"]
    ok, reason = screen(m, q)
    s0, e0 = ctx.window("train"); _, ve = ctx.window("valid"); _, he = ctx.window("holdout")
    style = style_for(tf, list(FAMILIES[family].styles))
    with session() as s:
        exp = Experiment(hypothesis_id=hypothesis_id, family=family, instrument=instrument, timeframe=tf, style=style,
                         params=json.dumps(p, sort_keys=True), fingerprint=fp, dataset_id=ctx.dataset_id,
                         train_start=s0.to_pydatetime(), train_end=e0.to_pydatetime(), valid_end=ve.to_pydatetime(),
                         holdout_end=he.to_pydatetime(), execution_assumptions=json.dumps(json_safe(res.assumptions)),
                         origin=origin, metrics=json.dumps(json_safe({k: v for k, v in m.items() if k != "monthly_returns"})),
                         status="passed_stage1" if ok else "rejected", rejection_reason="" if ok else reason)
        s.add(exp); s.flush()
        h = s.get(Hypothesis, hypothesis_id)
        if h:
            h.n_experiments += 1; h.n_passed_stage1 += int(ok)
        sid = None
        if ok:
            stg = Strategy(experiment_id=exp.id, parent_id=parent_id, name=f"{family}-{instrument}-{tf}-{exp.id}",
                           family=family, instrument=instrument, portfolio=ctx.portfolio, timeframe=tf, style=style,
                           params=exp.params, fingerprint=fp, stage=1, status="candidate",
                           summary=json.dumps(json_safe({"train": {k: m.get(k) for k in ("net_profit", "profit_factor", "n_trades", "sharpe", "max_drawdown")}})))
            s.add(stg); s.flush(); sid = stg.id
        else:
            s.add(Graveyard(fingerprint=fp, family=family, instrument=instrument, timeframe=tf, params=exp.params,
                            failed_stage=1, reason=reason))
    log(f"[explore] {family} {instrument} {tf} {p} -> {'CANDIDATE ' + str(sid) if ok else 'rejected: ' + reason}")
    if ok:
        from ..validation.pipeline import _report
        _report(sid, 1, True, {"train_metrics": {k: v for k, v in m.items() if k != "monthly_returns"}, "reason": ""})
    return sid


def explore(n: int, seed: int | None = None, log=print) -> list[int]:
    """Run up to n NEW experiments (duplicates are skipped and do not count)."""
    seed_hypotheses()
    rng = random.Random(seed)
    st = get_settings()
    cands, done, attempts = [], 0, 0
    while done < n and attempts < n * 10:
        attempts += 1
        h = pick_hypothesis(rng)
        pf = h.id.split(":")[1]
        insts, tfs = st["markets"][pf], allowed_tfs(h.family, pf)
        if not insts or not tfs:
            continue
        inst, tf = rng.choice(insts), rng.choice(tfs)
        params = {k: rng.choice(v) for k, v in FAMILIES[h.family].grid.items()}
        p = dict(params)
        if pf == "index" and h.family == "opening_range":
            p["session_tz"] = "America/New_York"
        if _tested(fingerprint(h.family, inst, tf, p)) or load_ctx(inst, tf) is None:
            continue
        sid = evaluate(h.family, inst, tf, params, h.id, log=log)
        done += 1
        if sid is not None:
            cands.append(sid)
    return cands


def evolve(generations: int = 2, pop: int = 8, seed: int | None = None, log=print) -> list[int]:
    """Evolve the most promising family/instrument/tf combination using train-only fitness."""
    rng = random.Random(seed)
    with session() as s:
        rows = list(s.scalars(select(Experiment).where(Experiment.status == "passed_stage1")))
    if not rows:
        return []
    combo = rng.choice([(r.family, r.instrument, r.timeframe, r.hypothesis_id) for r in rows])
    fam, inst, tf, hid = combo
    with session() as s:
        pool = list(s.scalars(select(Experiment).where(Experiment.family == fam, Experiment.instrument == inst,
                                                       Experiment.timeframe == tf)))
    def fit(e):
        m = json.loads(e.metrics)
        return (m.get("sr_daily") or 0) * min(1.0, (m.get("n_trades") or 0) / 30)
    pool.sort(key=fit, reverse=True)
    parents = [json.loads(e.params) for e in pool[:pop]]
    pid_by_fp = {}
    with session() as s:
        for e in pool[:pop]:
            st = s.scalars(select(Strategy).where(Strategy.experiment_id == e.id)).first()
            if st:
                pid_by_fp[e.fingerprint] = st.id
    grid = FAMILIES[fam].grid
    children_ids = []
    for g in range(generations):
        kids = []
        for _ in range(pop):
            a, b = rng.choice(parents), rng.choice(parents)
            child = {k: (a if rng.random() < 0.5 else b).get(k, rng.choice(grid[k])) for k in grid}
            if rng.random() < 0.7:
                nb = neighbors(fam, child)
                if nb:
                    child = {**rng.choice(nb), **({"session_tz": child["session_tz"]} if "session_tz" in child else {})}
            kids.append(child)
        for k in kids:
            parent_fp = fingerprint(fam, inst, tf, parents[0])
            sid = evaluate(fam, inst, tf, k, hid, origin="evolve", parent_id=pid_by_fp.get(parent_fp), log=log)
            if sid:
                children_ids.append(sid)
        parents = parents[: pop // 2] + kids[: pop // 2]
    audit("evolution", "generation_done", {"family": fam, "instrument": inst, "tf": tf, "children": children_ids})
    return children_ids
