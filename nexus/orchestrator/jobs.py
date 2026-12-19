"""Persistent job ledger: dedup (one running instance per job name), heartbeats, crash recovery."""
from __future__ import annotations
import datetime as dt, os, traceback
from contextlib import contextmanager
from sqlalchemy import select
from ..core.db import session, Job, utcnow, audit

STALE_AFTER = dt.timedelta(minutes=30)


def recover_stale(log=print) -> int:
    """Mark 'running' jobs whose worker died (stale heartbeat or dead pid) as abandoned."""
    n = 0
    with session() as s:
        for j in s.scalars(select(Job).where(Job.status == "running")):
            alive = _pid_alive(j.worker_pid) and j.worker_pid != os.getpid()
            if not alive or utcnow() - j.heartbeat_at > STALE_AFTER:
                j.status = "abandoned"; j.finished_at = utcnow(); j.error = "worker died or stalled; recovered on restart"
                n += 1
    if n:
        log(f"[jobs] recovered {n} abandoned job(s)"); audit("orchestrator", "recovered_jobs", {"n": n})
    return n


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        import psutil
        return psutil.pid_exists(pid)
    except Exception:
        return False


def is_running(name: str) -> bool:
    with session() as s:
        j = s.scalars(select(Job).where(Job.name == name, Job.status == "running")).first()
        return bool(j and utcnow() - j.heartbeat_at < STALE_AFTER and _pid_alive(j.worker_pid))


def last_success(name: str):
    with session() as s:
        j = s.scalars(select(Job).where(Job.name == name, Job.status == "ok").order_by(Job.finished_at.desc())).first()
        return j.finished_at if j else None


def last_finished(name: str):
    with session() as s:
        j = s.scalars(select(Job).where(Job.name == name, Job.status.in_(["ok", "failed"])).order_by(Job.finished_at.desc())).first()
        return j.finished_at if j else None


def heartbeat(job_id: int):
    with session() as s:
        j = s.get(Job, job_id)
        if j:
            j.heartbeat_at = utcnow()


@contextmanager
def run_job(name: str):
    """Usage: with run_job('x') as job: ... ; yields None if a live duplicate is already running."""
    if is_running(name):
        yield None; return
    with session() as s:
        j = Job(name=name, status="running", worker_pid=os.getpid()); s.add(j); s.flush(); jid = j.id
    holder = {"id": jid, "result": ""}
    try:
        yield holder
        with session() as s:
            j = s.get(Job, jid); j.status = "ok"; j.finished_at = utcnow(); j.result = str(holder.get("result", ""))[:4000]
    except Exception as e:
        with session() as s:
            j = s.get(Job, jid); j.status = "failed"; j.finished_at = utcnow()
            j.error = (repr(e) + "\n" + traceback.format_exc())[-4000:]
        audit("orchestrator", "job_failed", {"job": name, "error": repr(e)})
