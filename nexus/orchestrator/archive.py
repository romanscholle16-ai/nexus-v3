"""Export / import research history (experiments, strategies, stage reports, graveyard,
hypotheses, split plans, dataset provenance) as JSONL. Lets research survive machine moves
without shipping the database. Import is idempotent and never overwrites existing rows."""
from __future__ import annotations
import datetime as dt, json, sys
from pathlib import Path
from sqlalchemy import inspect, select
from ..core.db import (session, Experiment, Strategy, StageReport, Graveyard, Hypothesis, SplitPlan, Dataset, audit)

TABLES = [Hypothesis, SplitPlan, Dataset, Experiment, Strategy, StageReport, Graveyard]


def _row(o) -> dict:
    out = {}
    for c in inspect(o).mapper.column_attrs:
        v = getattr(o, c.key)
        out[c.key] = v.isoformat() if isinstance(v, dt.datetime) else v
    return out


def export(dest: str | Path) -> dict:
    dest = Path(dest); dest.mkdir(parents=True, exist_ok=True)
    counts = {}
    with session() as s:
        for M in TABLES:
            rows = [_row(o) for o in s.scalars(select(M))]
            if M is Dataset:   # provenance only: local file paths are machine specific
                for r in rows:
                    r["path"] = Path(r["path"]).name
            (dest / f"{M.__tablename__}.jsonl").write_text("\n".join(json.dumps(r, sort_keys=True) for r in rows) + ("\n" if rows else ""))
            counts[M.__tablename__] = len(rows)
    (dest / "MANIFEST.json").write_text(json.dumps({"exported_at": dt.datetime.now(dt.timezone.utc).isoformat(), "counts": counts}, indent=1))
    return counts


def import_archive(src: str | Path) -> dict:
    """Insert archived rows whose primary key does not exist yet. Datasets are imported as
    provenance records with status 'archived' (their files are not present locally)."""
    src = Path(src); counts = {}
    with session() as s:
        for M in TABLES:
            f = src / f"{M.__tablename__}.jsonl"
            if not f.exists():
                continue
            cols = {c.key: c for c in inspect(M).column_attrs}
            pk = inspect(M).primary_key[0].name
            n = 0
            for line in f.read_text().splitlines():
                if not line.strip():
                    continue
                r = json.loads(line)
                if s.get(M, r[pk]) is not None:
                    continue
                for k, v in list(r.items()):
                    col = cols.get(k)
                    if col is None:
                        r.pop(k); continue
                    if isinstance(v, str) and col.columns[0].type.python_type is dt.datetime:
                        r[k] = dt.datetime.fromisoformat(v)
                if M is Dataset:
                    r["validation_status"] = "archived"; r["path"] = f"(archived) {r['path']}"
                s.add(M(**r)); n += 1
            s.flush(); counts[M.__tablename__] = n
    audit("archive", "import", counts)
    return counts


if __name__ == "__main__":
    cmd, path = sys.argv[1], sys.argv[2]
    print(json.dumps(export(path) if cmd == "export" else import_archive(path)))
