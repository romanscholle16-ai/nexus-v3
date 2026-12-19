"""Stage 11 evaluation and live-deterioration monitoring of paper strategies."""
from __future__ import annotations
import json, math
import numpy as np
from sqlalchemy import select
from ..core.db import session, Strategy, PaperPosition, PaperOrder, StageReport, get_settings, utcnow, audit
from ..validation.pipeline import _report


def _backtest_expectancy(sid: int) -> tuple[float | None, float | None]:
    with session() as s:
        rep = s.scalars(select(StageReport).where(StageReport.strategy_id == sid, StageReport.stage == 6)).first()
    if not rep:
        return None, None
    m = json.loads(rep.details).get("metrics", {})
    return m.get("expectancy_r"), m.get("n_trades")


def evaluate_paper(log=print) -> dict:
    q = get_settings()["qualification"]
    out = {}
    with session() as s:
        strats = list(s.scalars(select(Strategy).where(Strategy.status.in_(["paper", "qualified"]))))
    for st in strats:
        with session() as s:
            closed = list(s.scalars(select(PaperPosition).where(PaperPosition.strategy_id == st.id, PaperPosition.is_open == False)))
            orders = list(s.scalars(select(PaperOrder).where(PaperOrder.strategy_id == st.id, PaperOrder.intent == "open",
                                                             PaperOrder.status.in_(["filled", "partial"]))))
        rs = [p.pnl_net / p.risk_amount for p in closed if p.risk_amount > 0]
        slip = [abs(o.fill_price - o.expected_price) / o.expected_price * 1e4 for o in orders if o.fill_price]
        with session() as s:
            r10 = s.scalars(select(StageReport).where(StageReport.strategy_id == st.id, StageReport.stage == 10,
                                                      StageReport.passed == True)).first()
        days = (utcnow() - r10.created_at).total_seconds() / 86400 if (r10 and st.status == "paper") else None
        info = {"closed_trades": len(rs), "paper_avg_r": float(np.mean(rs)) if rs else None,
                "avg_entry_slippage_bps_vs_signal_close": float(np.mean(slip)) if slip else None, "days_in_paper": days}
        # deterioration: rolling losses well beyond expectation -> suspend
        if len(rs) >= 10 and np.mean(rs[-10:]) < -0.5:
            with session() as s:
                x = s.get(Strategy, st.id); x.status = "suspended"
            audit("monitor", "strategy_suspended", {"strategy": st.id, "reason": "last 10 paper trades avg R < -0.5"})
            info["action"] = "suspended"
        elif st.status == "paper" and not _has_stage(st.id, 11) and days is not None and days >= q["paper_min_days"] and len(rs) >= q["paper_min_trades"]:
            bt_r, _ = _backtest_expectancy(st.id)
            se = (np.std(rs, ddof=1) / math.sqrt(len(rs))) if len(rs) > 1 else 1.0
            ok = bt_r is not None and np.mean(rs) >= bt_r - 2 * se and np.mean(rs) > -0.1
            _report(st.id, 11, ok, {**info, "backtest_expectancy_r": bt_r, "se": se,
                                    "reason": "" if ok else f"paper avg R {np.mean(rs):.3f} inconsistent with backtest {bt_r}"})
            if ok:
                final_qualification(st.id, log)
            info["stage11"] = ok
        elif st.status == "paper" and st.stage >= 11:
            from ..specs.specs import get_spec
            if get_spec(st.instrument).verification()["fully_verified"]:
                final_qualification(st.id, log)   # specs were verified since: retry stage 12
        out[st.id] = info
    return out


def final_qualification(sid: int, log=print):
    from ..specs.specs import get_spec
    with session() as s:
        st = s.get(Strategy, sid)
        reports = {r.stage: r.passed for r in s.scalars(select(StageReport).where(StageReport.strategy_id == sid))}
    v = get_spec(st.instrument).verification()
    all_ok = all(reports.get(k) for k in range(1, 12))
    ok = all_ok and v["fully_verified"]
    det = {"stages": reports, "spec_verification": v,
           "reason": "" if ok else ("BTCC specification not verified: " + ", ".join(v["unverified"]) if all_ok else "prior stage missing")}
    if ok:
        _report(sid, 12, True, det)
        with session() as s:
            s.get(Strategy, sid).status = "qualified"
    else:
        # not a failure of the strategy: it stays in paper trading, blocked from qualification
        with session() as s:
            s.add(StageReport(strategy_id=sid, stage=12, name="final_qualification", passed=False,
                              details=json.dumps(det, default=str)))
    log(f"[qualify] strategy {sid}: {'QUALIFIED' if ok else 'blocked - ' + det['reason']}")


def _has_stage(sid: int, stage: int) -> bool:
    with session() as s:
        return s.scalars(select(StageReport).where(StageReport.strategy_id == sid, StageReport.stage == stage)).first() is not None
