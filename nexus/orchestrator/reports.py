"""Daily research report (markdown) written to var/reports/."""
from __future__ import annotations
import json
from sqlalchemy import select, func
from ..core.config import REPORT_DIR
from ..core.db import session, Experiment, Strategy, Graveyard, utcnow


def daily_report() -> str:
    with session() as s:
        n_exp = s.scalar(select(func.count()).select_from(Experiment))
        by_status = dict(s.execute(select(Strategy.status, func.count()).group_by(Strategy.status)).all())
        by_stage = dict(s.execute(select(Graveyard.failed_stage, func.count()).group_by(Graveyard.failed_stage)).all())
        best = list(s.scalars(select(Strategy).where(Strategy.status.in_(["paper", "qualified"]))))
    lines = [f"# NEXUS daily report {utcnow():%Y-%m-%d %H:%M} UTC", "",
             f"* Experiments in registry: {n_exp}", f"* Strategies by status: {by_status}",
             f"* Graveyard by failed stage: {by_stage}", "", "## Paper / qualified strategies"]
    lines += [f"* #{b.id} {b.name} stage={b.stage} status={b.status} compat={b.compat_score:.2f}" for b in best] or ["* none"]
    lines += ["", "All results are simulated (backtest/paper). No live trading. BTCC specs unverified -> no strategy can be final-qualified until verified."]
    p = REPORT_DIR / f"report_{utcnow():%Y%m%d}.md"
    p.write_text("\n".join(lines))
    return str(p)
