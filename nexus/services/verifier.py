"""Independent verification service: periodically re-checks every strategy in paper/qualified status
from the stored dataset with an independent fee/P&L/liquidation-fee implementation (validation.reproduce),
and flags (never silently edits) strategies whose results no longer reconcile."""
from __future__ import annotations
import json
from sqlalchemy import select
from ..core.db import session, Strategy, audit


def verify_all(limit: int = 10) -> dict:
    from ..validation.context import load_ctx
    from ..validation.reproduce import reproduce
    with session() as s:
        strats = [(x.id, x.family, x.instrument, x.timeframe, json.loads(x.params))
                  for x in s.scalars(select(Strategy).where(Strategy.status.in_(["paper", "qualified"])).limit(limit))]
    out = []
    for sid, fam, inst, tf, params in strats:
        ctx = load_ctx(inst, tf)
        if ctx is None:
            out.append({"strategy": sid, "passed": None, "reason": "no data"}); continue
        r = reproduce(ctx, fam, params)
        # a new dataset version (fresh bars) legitimately changes the hash; reconciliation must still hold
        recon = r["deterministic"] and r["max_gross_diff"] < 1e-6 and r["max_fee_diff"] < 1e-6 \
            and r["max_liq_fee_diff"] < 1e-6 and r["ledger_diff"] < 1e-6
        out.append({"strategy": sid, "passed": bool(recon), "dataset_version_current": r["dataset_hash_ok"],
                    "max_fee_diff": r["max_fee_diff"], "ledger_diff": r["ledger_diff"]})
        if not recon:
            audit("independent_verification", "verification_failed", {"strategy": sid, "details": r})
    audit("independent_verification", "verified", {"n": len(out), "failed": [o["strategy"] for o in out if o["passed"] is False]})
    return {"results": out}
