"""Persistent task queue with priority, dedup, retries with exponential backoff and crash recovery.
Tasks are never deleted: 'dead' tasks (attempts exhausted) stay visible for review."""
from __future__ import annotations
import datetime as dt, json, os, traceback
from sqlalchemy import select, func
from ..core.db import session, Task, utcnow, audit

STALE = dt.timedelta(minutes=45)
BACKOFF_BASE_S = 60


def enqueue(service: str, kind: str, payload: dict, dedup_key: str, priority: float = 1.0, max_attempts: int = 3) -> int | None:
    """Add a task unless an identical one (same dedup_key) is queued or running. Returns task id or None."""
    with session() as s:
        dup = s.scalars(select(Task).where(Task.dedup_key == dedup_key, Task.status.in_(["queued", "running"]))).first()
        if dup:
            return None
        t = Task(service=service, kind=kind, payload=json.dumps(payload, sort_keys=True), dedup_key=dedup_key,
                 priority=priority, max_attempts=max_attempts)
        s.add(t); s.flush()
        return t.id


def claim(kinds: list[str] | None = None) -> dict | None:
    """Atomically claim the highest-priority runnable task (single worker process, guarded by PID lock)."""
    with session() as s:
        q = select(Task).where(Task.status == "queued", Task.not_before <= utcnow())
        if kinds:
            q = q.where(Task.kind.in_(kinds))
        t = s.scalars(q.order_by(Task.priority.desc(), Task.id)).first()
        if not t:
            return None
        t.status = "running"; t.attempts += 1; t.started_at = utcnow(); t.worker_pid = os.getpid()
        return {"id": t.id, "service": t.service, "kind": t.kind, "payload": json.loads(t.payload), "attempts": t.attempts}


def complete(task_id: int, result) -> None:
    with session() as s:
        t = s.get(Task, task_id)
        t.status = "done"; t.finished_at = utcnow(); t.result = json.dumps(result, default=str)[:4000]; t.error = ""


def fail(task_id: int, exc: BaseException) -> str:
    """Record a failure; requeue with exponential backoff, or mark 'dead' after max_attempts."""
    with session() as s:
        t = s.get(Task, task_id)
        t.error = (repr(exc) + "\n" + traceback.format_exc())[-4000:]
        if t.attempts >= t.max_attempts:
            t.status = "dead"; t.finished_at = utcnow()
            audit(t.service, "task_dead", {"task": t.id, "kind": t.kind, "error": repr(exc)})
        else:
            t.status = "queued"; t.not_before = utcnow() + dt.timedelta(seconds=BACKOFF_BASE_S * 2 ** (t.attempts - 1))
        return t.status


def recover_stale(log=print, at_startup: bool = True) -> int:
    """Requeue tasks left 'running' by a dead worker (the attempt counts against max_attempts).
    At worker startup every 'running' task is orphaned: the worker holds a single-instance PID lock."""
    from ..orchestrator.jobs import _pid_alive
    n = 0
    with session() as s:
        for t in s.scalars(select(Task).where(Task.status == "running")):
            orphan = at_startup or not _pid_alive(t.worker_pid)
            if orphan or (t.started_at and utcnow() - t.started_at > STALE):
                t.error = "worker died or stalled; requeued"
                t.status = "dead" if t.attempts >= t.max_attempts else "queued"
                t.not_before = utcnow(); n += 1
    if n:
        log(f"[queue] recovered {n} interrupted task(s)"); audit("orchestrator", "recovered_tasks", {"n": n})
    return n


def stats() -> dict:
    with session() as s:
        rows = s.execute(select(Task.status, func.count()).group_by(Task.status)).all()
    return {k: v for k, v in rows}


def run_one(handlers: dict, kinds: list[str] | None = None, log=print) -> dict | None:
    """Claim and execute one task with the matching handler. Returns the task dict or None if idle."""
    t = claim(kinds)
    if not t:
        return None
    h = handlers.get(t["kind"])
    try:
        if h is None:
            raise KeyError(f"no handler for task kind {t['kind']}")
        res = h(**t["payload"])
        complete(t["id"], res); t["status"] = "done"; t["result"] = res
    except Exception as e:
        t["status"] = fail(t["id"], e); t["error"] = repr(e)
        log(f"[queue] task {t['id']} {t['kind']} failed ({t['status']}): {e!r}")
    return t
