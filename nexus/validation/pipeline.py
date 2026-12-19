"""12-stage qualification pipeline. A failed stage stops progression and buries the strategy.

Stages: 1 screen (train) | 2 sample size | 3 parameter stability + PBO | 4 walk-forward + DSR |
5 untouched holdout | 6 cost stress | 7 regimes | 8 Monte Carlo + bootstrap | 9 independent
reproduction | 10 real-time compatibility | 11 paper trading | 12 final qualification.
"""
from __future__ import annotations
import json, random
import numpy as np
import pandas as pd
from sqlalchemy import select, func
from ..core.db import session, Strategy, StageReport, Graveyard, Experiment, get_settings, audit, utcnow
from ..backtest.metrics import json_safe
from ..strategies.families import FAMILIES, neighbors, signals
from . import stats as ST
from .context import load_ctx, Ctx
from .runner import run_window
from .reproduce import reproduce
from .compat import compatibility

STAGE_NAMES = {1: "initial_screen", 2: "sample_size", 3: "parameter_stability", 4: "walk_forward",
               5: "holdout_oos", 6: "cost_stress", 7: "regime", 8: "monte_carlo", 9: "reproduction",
               10: "realtime_compat", 11: "paper_trading", 12: "final_qualification"}


def screen(m: dict, q: dict) -> tuple[bool, str]:
    if m.get("n_trades", 0) < max(10, q["min_trades"] // 3):
        return False, f"too few train trades ({m.get('n_trades', 0)})"
    if m.get("net_profit", 0) <= 0:
        return False, f"net loss on train ({m.get('net_profit', 0):.2f})"
    if (m.get("profit_factor") or 0) < q["min_profit_factor"]:
        return False, f"profit factor {m.get('profit_factor', 0):.2f} < {q['min_profit_factor']}"
    return True, "ok"


def _report(sid: int, stage: int, passed: bool, details: dict):
    with session() as s:
        s.add(StageReport(strategy_id=sid, stage=stage, name=STAGE_NAMES[stage], passed=passed,
                          details=json.dumps(json_safe(details), default=str)))
        st = s.get(Strategy, sid)
        st.updated_at = utcnow()
        if passed:
            st.stage = max(st.stage, stage)
        else:
            st.status = "rejected"
            s.add(Graveyard(fingerprint=st.fingerprint, family=st.family, instrument=st.instrument,
                            timeframe=st.timeframe, params=st.params, failed_stage=stage,
                            reason=details.get("reason", ""), strategy_id=sid))
    audit("validator", f"stage{stage}_{'pass' if passed else 'fail'}", {"strategy": sid, "reason": details.get("reason", "")})


def n_trials(ctx: Ctx, floor: int = 100) -> tuple[int, float]:
    """Multiple-testing count = every experiment in the portfolio's search space (all instruments,
    timeframes and families), floored so early candidates are not judged against a tiny registry."""
    with session() as s:
        rows = s.scalars(select(Experiment.metrics)
                         .where(Experiment.instrument.in_(get_settings()["markets"][ctx.portfolio]))).all()
    srs = [json.loads(r).get("sr_daily") for r in rows]
    srs = [x for x in srs if x]   # zero-trade experiments carry no Sharpe information
    var = float(np.var(srs, ddof=1)) if len(srs) > 2 else 0.0
    return max(len(rows), floor), var


def _daily(res) -> np.ndarray:
    return ST.daily_returns(res.equity).to_numpy()


def stage2(ctx, st, p, q):
    _, m = run_window(ctx, st.family, p, "trainvalid")
    ok = m["n_trades"] >= q["min_trades"]
    return ok, {"n_trades_trainvalid": m["n_trades"], "required": q["min_trades"],
                "reason": "" if ok else f"only {m['n_trades']} trades on train+valid (< {q['min_trades']})"}


def stage3(ctx, st, p, q):
    base_res, base = run_window(ctx, st.family, p, "train")
    nb = neighbors(st.family, p)
    rows = []
    for x in nb:
        _, m = run_window(ctx, st.family, x, "train")
        rows.append({"params": x, "net_profit": m.get("net_profit", 0), "sr_daily": m.get("sr_daily", 0),
                     "pf": m.get("profit_factor", 0)})
    frac = float(np.mean([r["net_profit"] > 0 for r in rows])) if rows else 0.0
    med = float(np.median([r["sr_daily"] for r in rows])) if rows else 0.0
    # PBO across the configuration set (base + neighbours + random grid samples) on train+valid
    g = FAMILIES[st.family].grid
    rng = random.Random(st.id)
    configs = [p] + nb
    for _ in range(8):
        c = {k: rng.choice(v) for k, v in g.items()}
        if c not in configs:
            configs.append(c)
    series = {}
    for j, c in enumerate(configs):
        res, _ = run_window(ctx, st.family, c, "trainvalid")
        series[j] = ST.daily_returns(res.equity)
    M = pd.DataFrame(series).fillna(0.0).to_numpy()
    pbo = ST.pbo_cscv(M, S=8)
    fails = []
    if frac < 0.6:
        fails.append(f"neighbour profitability {frac:.0%} < 60%")
    if med < 0.5 * base.get("sr_daily", 0):
        fails.append(f"median neighbour SR {med:.4f} < half of base {base.get('sr_daily', 0):.4f}")
    if pbo["pbo"] > q["max_pbo"]:
        fails.append(f"PBO {pbo['pbo']:.2f} > {q['max_pbo']}")
    ok = not fails
    reason = "; ".join(fails)
    return ok, {"neighbors": rows, "frac_profitable": frac, "median_neighbor_sr": med,
                "base_sr": base.get("sr_daily", 0), "pbo": pbo, "n_configs": len(configs), "reason": reason}


def stage4(ctx, st, p, q):
    """Walk-forward: every OOS fold lies inside the VALIDATION window (never seen by discovery).
    Each fold re-optimises over {chosen params + neighbours} on a trailing in-sample window."""
    s, e = ctx.window("trainvalid")
    idx = ctx.df.loc[s:e].index
    v0 = int(np.searchsorted(idx.values, np.datetime64(ctx.train_end)))
    K = 4
    folds = np.array_split(np.arange(v0, len(idx)), K)
    is_len = max(v0 // 2, 200)
    embargo = max(5, len(idx) // 200)
    cands = [p] + neighbors(st.family, p)
    oos = []
    for k in range(K):
        f0 = folds[k][0]
        is_s, is_e = idx[max(0, f0 - embargo - is_len)], idx[max(1, f0 - embargo)]
        best, best_sr = None, -1e9
        for c in cands:   # re-optimise inside the in-sample window only
            _, m = run_window(ctx, st.family, c, start=is_s, end=is_e)
            if m.get("sr_daily", -1e9) > best_sr and m.get("n_trades", 0) >= 3:
                best, best_sr = c, m["sr_daily"]
        best = best or p
        o_s = idx[f0]; o_e = idx[folds[k][-1]]
        res, m = run_window(ctx, st.family, best, start=o_s, end=o_e)
        oos.append({"fold": k, "is": [str(is_s), str(is_e)], "oos": [str(o_s), str(o_e)], "params": best,
                    "net_profit": m.get("net_profit", 0), "n_trades": m.get("n_trades", 0),
                    "pf": m.get("profit_factor", 0), "ret": m.get("total_return", 0)})
    pos_frac = float(np.mean([f["net_profit"] > 0 for f in oos]))
    agg = float(np.sum([f["net_profit"] for f in oos]))
    res_tv, m_tv = run_window(ctx, st.family, p, "trainvalid")
    N, var_sr = n_trials(ctx, q.get("min_dsr_trials", 100))
    d = _daily(res_tv)
    dsr = ST.deflated_sharpe(d, N, max(var_sr, 1.0 / max(len(d), 1)))
    fails = []
    if pos_frac < q["min_wf_positive_frac"]:
        fails.append(f"WF positive folds {pos_frac:.0%} < {q['min_wf_positive_frac']:.0%}")
    if agg <= 0:
        fails.append(f"aggregate OOS profit {agg:.2f} <= 0")
    if dsr["dsr"] < q["min_dsr"]:
        fails.append(f"DSR {dsr['dsr']:.3f} < {q['min_dsr']} (SR {dsr['sr']:.4f}/day vs benchmark {dsr['sr0']:.4f} at {N} trials)")
    ok = not fails
    reason = "; ".join(fails)
    return ok, {"folds": oos, "positive_frac": pos_frac, "aggregate_oos_profit": agg, "embargo_bars": embargo,
                "dsr": dsr, "reason": reason}


def stage5(ctx, st, p, q):
    with session() as s:   # the holdout may be evaluated exactly once per strategy
        prior = s.scalar(select(func.count()).select_from(StageReport).where(StageReport.strategy_id == st.id,
                                                                              StageReport.stage == 5))
    if prior:
        return False, {"reason": "holdout already used for this strategy; re-evaluation forbidden"}
    _, tv = run_window(ctx, st.family, p, "trainvalid")
    _, m = run_window(ctx, st.family, p, "holdout")
    if m.get("n_trades", 0) < q.get("min_holdout_trades", 5):
        # not enough unseen data yet: DEFER (no verdict, holdout not consumed). Only the trade
        # count is inspected; P&L is not used. The holdout grows as new data arrives.
        return None, {"reason": f"deferred: {m.get('n_trades', 0)} holdout trades so far"}
    with session() as s:
        uses = s.scalar(select(func.count()).select_from(StageReport).join(Strategy, Strategy.id == StageReport.strategy_id)
                        .where(StageReport.stage == 5, Strategy.portfolio == ctx.portfolio))
    ok = m.get("net_profit", 0) > 0 and (m.get("profit_factor") or 0) >= 1.1
    return ok, {"holdout": m, "trainvalid_sr": tv.get("sr_daily"), "holdout_sr": m.get("sr_daily"),
                "holdout_prior_uses_in_portfolio": uses,
                "reason": "" if ok else f"holdout trades={m.get('n_trades', 0)} net={m.get('net_profit', 0):.2f} pf={m.get('profit_factor', 0)}"}


def stage6(ctx, st, p, q):
    mult = q["cost_stress_mult"]
    _, m = run_window(ctx, st.family, p, "all", cost_mult=mult)
    ok = m.get("net_profit", 0) > 0
    return ok, {"cost_mult": mult, "metrics": m,
                "reason": "" if ok else f"unprofitable at {mult}x costs (net {m.get('net_profit', 0):.2f})"}


def stage7(ctx, st, p, q):
    res, _ = run_window(ctx, st.family, p, "all")
    t = res.trades_df()
    if t.empty:
        return False, {"reason": "no trades"}
    t = t[t["regime"] != "unknown"]
    by = t.groupby("regime")["net_pnl"].agg(["sum", "count"]).reset_index()
    pos = by[(by["sum"] > 0) & (by["count"] >= 5)]
    total = t["net_pnl"].sum()
    conc = float(by["sum"].max() / total) if total > 0 else 9.9
    ok = len(pos) >= q["min_regimes_positive"] and conc <= 1.25
    return ok, {"by_regime": by.to_dict("records"), "positive_regimes": len(pos), "concentration": conc,
                "reason": "" if ok else f"profitable in {len(pos)} regimes (need {q['min_regimes_positive']}), concentration {conc:.2f}"}


def stage8(ctx, st, p, q):
    res, m = run_window(ctx, st.family, p, "all")
    t = res.trades_df()
    st_ = get_settings()
    per_year = int(max(m.get("trades_per_week", 0) * 52, 10))
    mc = ST.monte_carlo_trades((t["net_pnl"] / t["risk_amount"]).to_numpy() if len(t) else np.array([]),
                               ctx.cfg.risk_per_trade, per_year, dd_threshold=st_["risk"]["max_drawdown_suspend"])
    bs = ST.block_bootstrap_sharpe(_daily(res))
    ok = mc.get("p_loss", 1) <= 0.2 and mc.get("p_survival_50dd", 0) >= 0.99 and bs.get("lo95", 0) > 0 \
        and mc.get("p_dd_breach", 1) <= 0.5
    return ok, {"monte_carlo": mc, "bootstrap_sharpe": bs, "expectancy_r_1x": m.get("expectancy_r"),
                "reason": "" if ok else f"MC p_loss {mc.get('p_loss')}, p_dd_breach {mc.get('p_dd_breach')}, bootstrap SR lo95 {bs.get('lo95')}"}


def stage9(ctx, st, p, q):
    r = reproduce(ctx, st.family, p)
    return r["passed"], r


def stage10(ctx, st, p, q):
    r = compatibility(ctx, st.family, p)
    with session() as s:
        s.get(Strategy, st.id).compat_score = r["score"]
    return r["passed"], r


STAGES = {2: stage2, 3: stage3, 4: stage4, 5: stage5, 6: stage6, 7: stage7, 8: stage8, 9: stage9, 10: stage10}


def advance(strategy_id: int, log=print) -> int:
    """Run offline stages 2..10 in order. Returns the highest stage passed."""
    q = get_settings()["qualification"]
    with session() as s:
        st = s.get(Strategy, strategy_id)
    if st.status not in ("candidate",):
        return st.stage
    ctx = load_ctx(st.instrument, st.timeframe)
    if ctx is None:
        return st.stage
    p = json.loads(st.params)
    for k in range(st.stage + 1, 11):
        try:
            ok, det = STAGES[k](ctx, st, p, q)
        except Exception as e:   # a crashing validator never passes a strategy
            ok, det = False, {"reason": f"validator error: {e!r}"}
        if ok is None:            # deferred (e.g. holdout not yet long enough): retry next cycle
            log(f"[validate] strategy {strategy_id} stage {k} {STAGE_NAMES[k]}: DEFERRED {det.get('reason', '')}")
            return k - 1
        _report(strategy_id, k, ok, det)
        log(f"[validate] strategy {strategy_id} stage {k} {STAGE_NAMES[k]}: {'PASS' if ok else 'FAIL'} {det.get('reason', '')}")
        if not ok:
            return k - 1
        with session() as s:
            st = s.get(Strategy, strategy_id)
    with session() as s:
        st = s.get(Strategy, strategy_id); st.status = "paper"
    audit("validator", "promoted_to_paper", {"strategy": strategy_id})
    return 10
