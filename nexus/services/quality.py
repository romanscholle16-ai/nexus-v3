"""Data quality service: freshness, validation status, history coverage and data-source health."""
from __future__ import annotations
import datetime as dt, json
from sqlalchemy import select
from ..core.db import session, Dataset, SourceHealth, get_settings, audit, utcnow

TF_MIN = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "12h": 720, "1d": 1440}


def _max_age(tf: str, portfolio: str) -> dt.timedelta:
    # crypto trades 24/7: data older than 2 days + one bar is stale; indices close on weekends/holidays
    base = dt.timedelta(days=2 if portfolio == "crypto" else 4)
    return base + dt.timedelta(minutes=TF_MIN.get(tf, 1440))


def check(record: bool = True) -> dict:
    st = get_settings(); now = utcnow(); items = []
    with session() as s:
        for pf in ("crypto", "index"):
            for inst in st["markets"][pf]:
                for tf in st["timeframes"]:
                    ds = s.scalars(select(Dataset).where(Dataset.kind == "clean", Dataset.instrument == inst,
                                                         Dataset.resolution == tf, Dataset.data_type == "ohlcv",
                                                         Dataset.validation_status != "archived")
                                   .order_by(Dataset.version.desc())).first()
                    if ds is None:
                        items.append({"instrument": inst, "timeframe": tf, "status": "MISSING",
                                      "detail": "no clean dataset (source has no history for this resolution or not yet ingested)"})
                        continue
                    age = now - ds.end_ts if ds.end_ts else None
                    rep = json.loads(ds.quality_report or "{}").get("post_clean", {})
                    status = "OK"
                    if ds.validation_status == "rejected":
                        status = "REJECTED"
                    elif age is not None and age > _max_age(tf, pf):
                        status = "STALE"
                    elif ds.validation_status != "pass":
                        status = "WARN"
                    items.append({"instrument": inst, "timeframe": tf, "status": status, "dataset_id": ds.id,
                                  "version": ds.version, "rows": ds.rows, "source": ds.source,
                                  "start": ds.start_ts.isoformat() if ds.start_ts else None,
                                  "end": ds.end_ts.isoformat() if ds.end_ts else None,
                                  "age_hours": round(age.total_seconds() / 3600, 1) if age else None,
                                  "validation": ds.validation_status, "gaps": rep.get("gaps"), "sha256": ds.sha256[:12]})
        sources = [{"host": h.host, "ok": h.ok_count, "fail": h.fail_count, "consecutive_failures": h.consecutive_failures,
                    "last_ok": h.last_ok.isoformat() if h.last_ok else None,
                    "last_failure": h.last_failure.isoformat() if h.last_failure else None,
                    "last_error": h.last_error[:200], "latency_ms": h.last_latency_ms,
                    "status": "DOWN" if h.consecutive_failures >= 3 else ("DEGRADED" if h.consecutive_failures else "UP")}
                   for h in s.scalars(select(SourceHealth))]
    summary = {k: sum(1 for i in items if i["status"] == k) for k in ("OK", "STALE", "MISSING", "REJECTED", "WARN")}
    if record:
        audit("data_quality", "check", {"summary": summary, "sources_down": [x["host"] for x in sources if x["status"] == "DOWN"]})
    return {"summary": summary, "datasets": items, "sources": sources}
