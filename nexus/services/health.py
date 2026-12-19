"""Health service: processes, heartbeats, resources, queue, last successful work and recent errors."""
from __future__ import annotations
import datetime as dt, json, os, shutil
from sqlalchemy import select
from ..core.config import VAR, ROOT, API_PORT
from ..core.db import session, Job, AuditLog, Experiment, Task, utcnow


def _age(path) -> float | None:
    try:
        ts = dt.datetime.fromisoformat(path.read_text().strip())
        return (utcnow() - ts.replace(tzinfo=None)).total_seconds()
    except Exception:
        return None


def resources() -> dict:
    out = {}
    try:
        import psutil
        out["cpu_pct"] = psutil.cpu_percent(interval=0.2)
        vm = psutil.virtual_memory(); out["mem_pct"] = vm.percent; out["mem_avail_mb"] = round(vm.available / 2**20)
    except Exception:
        pass
    du = shutil.disk_usage(ROOT); out["disk_free_gb"] = round(du.free / 2**30, 2)
    return out


def busy(cpu_max: float = 85.0, mem_min_mb: int = 700, disk_min_gb: float = 1.0) -> str:
    """Resource-aware scheduling: returns a reason to defer heavy research work, or ''."""
    r = resources()
    if r.get("cpu_pct", 0) > cpu_max:
        return f"cpu {r['cpu_pct']}% > {cpu_max}%"
    if r.get("mem_avail_mb", 10**9) < mem_min_mb:
        return f"available memory {r['mem_avail_mb']}MB < {mem_min_mb}MB"
    if r["disk_free_gb"] < disk_min_gb:
        return f"disk free {r['disk_free_gb']}GB < {disk_min_gb}GB"
    return ""


def snapshot() -> dict:
    from ..orchestrator.lock import read_pid, pid_alive
    from .queue import stats as qstats
    hb = _age(VAR / "worker.heartbeat")
    procs = {n: {"pid": read_pid(n), "alive": bool(pid_alive(read_pid(n)))} for n in ("supervisor", "api", "worker")}
    with session() as s:
        def last(name):
            j = s.scalars(select(Job).where(Job.name == name, Job.status == "ok").order_by(Job.finished_at.desc())).first()
            return j.finished_at.isoformat() if j else None
        last_exp = s.scalars(select(Experiment).order_by(Experiment.id.desc())).first()
        running = [{"name": j.name, "since": j.started_at.isoformat()} for j in s.scalars(select(Job).where(Job.status == "running"))]
        running += [{"name": f"task:{t.kind}", "since": t.started_at.isoformat() if t.started_at else None}
                    for t in s.scalars(select(Task).where(Task.status == "running"))]
        errs = [{"ts": a.ts.isoformat(), "actor": a.actor, "event": a.event, "details": a.details[:300]}
                for a in s.scalars(select(AuditLog).where(AuditLog.event.in_(
                    ["job_failed", "task_dead", "verification_failed", "paper_error", "scheduler_error"]))
                    .order_by(AuditLog.id.desc()).limit(10))]
        js = [{"name": j.name, "error": j.error[:300], "at": j.finished_at.isoformat() if j.finished_at else None}
              for j in s.scalars(select(Job).where(Job.status == "failed").order_by(Job.id.desc()).limit(5))]
    return {
        "time": utcnow().isoformat(), "processes": procs,
        "scheduler": {"heartbeat_age_s": hb, "ok": hb is not None and hb < 120},
        "last_success": {k: last(k) for k in ("data_refresh", "research_cycle", "evolution", "monitor", "backup", "services")},
        "last_experiment": {"id": last_exp.id, "at": last_exp.created_at.isoformat() if getattr(last_exp, "created_at", None) else None} if last_exp else None,
        "active_jobs": running, "queue": qstats(), "recent_errors": errs, "failed_jobs": js,
        "resources": resources(), "port": API_PORT, "paused_flag": (VAR / "STOP").exists(),
    }
