"""Re-run every recorded experiment on its train window and compare with the stored metrics."""
from __future__ import annotations
import json, sys
from pathlib import Path
from sqlalchemy import select
from ..core.db import session, Experiment, Dataset
from ..validation.context import load_ctx
from ..validation.runner import run_window


def reproduce_all(out: str | None = None, log=print) -> dict:
    with session() as s:
        exps = list(s.scalars(select(Experiment).order_by(Experiment.id)))
    rows, summary = [], {"reproduced": 0, "mismatch": 0, "dataset_changed": 0, "no_data": 0}
    for e in exps:
        ctx = load_ctx(e.instrument, e.timeframe)
        if ctx is None:
            rows.append({"id": e.id, "result": "no_data"}); summary["no_data"] += 1; continue
        with session() as s:
            orig = s.get(Dataset, e.dataset_id)
        same_ds = orig is not None and orig.sha256 == ctx.dataset_sha
        start, end = e.train_start, e.train_end
        import pandas as pd
        import dataclasses
        from ..specs.specs import get_spec
        sv = json.loads(e.execution_assumptions or "{}").get("spec_version")
        rctx = dataclasses.replace(ctx, spec=get_spec(e.instrument, sv)) if sv else ctx   # pin recorded spec version
        _, m = run_window(rctx, e.family, json.loads(e.params), start=pd.Timestamp(start), end=pd.Timestamp(end))
        old = json.loads(e.metrics)
        ok = m.get("n_trades") == old.get("n_trades") and abs((m.get("net_profit") or 0) - (old.get("net_profit") or 0)) < 1e-6
        if not ok and not same_ds:
            # the dataset was rebuilt since (e.g. a rolling source window): re-run on the original version
            octx = load_ctx(e.instrument, e.timeframe, dataset_id=e.dataset_id)
            if octx is not None:
                octx = dataclasses.replace(octx, spec=get_spec(e.instrument, sv)) if sv else octx
                _, m = run_window(octx, e.family, json.loads(e.params), start=pd.Timestamp(start), end=pd.Timestamp(end))
                ok = m.get("n_trades") == old.get("n_trades") and abs((m.get("net_profit") or 0) - (old.get("net_profit") or 0)) < 1e-6
                same_ds = "original version re-used"
        res = "reproduced" if ok else ("dataset_changed" if same_ds is False else "mismatch")
        summary[res] += 1
        rows.append({"id": e.id, "family": e.family, "instrument": e.instrument, "tf": e.timeframe, "result": res,
                     "stored": {"n_trades": old.get("n_trades"), "net_profit": old.get("net_profit")},
                     "rerun": {"n_trades": m.get("n_trades"), "net_profit": m.get("net_profit")}, "same_dataset_hash": same_ds})
    rep = {"summary": summary, "experiments": rows}
    if out:
        Path(out).write_text(json.dumps(rep, indent=1, default=str))
    log(json.dumps(summary))
    return rep


if __name__ == "__main__":
    reproduce_all(sys.argv[1] if len(sys.argv) > 1 else None)
