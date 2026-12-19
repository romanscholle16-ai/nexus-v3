"""NEXUS autonomous worker: data refresh, research cycles, evolution, validation, paper trading,
monitoring, reports and backups. Runs without Claude/any AI service. Single instance (PID lock)."""
from __future__ import annotations
import datetime as dt, json, logging, os, signal, sys, threading, time
from logging.handlers import RotatingFileHandler
from sqlalchemy import select
from ..core.config import VAR, LOG_DIR, REPORT_DIR
from ..core.db import session, Strategy, get_settings, audit, utcnow, Experiment
from . import jobs
from .lock import acquire_lock, release_lock

log_ = logging.getLogger("nexus.worker")
STOP = threading.Event()
HEARTBEAT_FILE = VAR / "worker.heartbeat"


def setup_logging():
    h = RotatingFileHandler(LOG_DIR / "worker.log", maxBytes=5_000_000, backupCount=5)
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log_.addHandler(h); log_.addHandler(logging.StreamHandler(sys.stdout)); log_.setLevel(logging.INFO)


def L(msg):
    log_.info(msg)


def due(name: str, minutes: float) -> bool:
    last = jobs.last_finished(name)
    return last is None or utcnow() - last >= dt.timedelta(minutes=minutes)


def job_data():
    from ..data.pipeline import refresh_all
    with jobs.run_job("data_refresh") as j:
        if j:
            j["result"] = json.dumps(refresh_all(log=L))


def _handlers():
    from ..services.coordinator import run_experiment
    from ..validation.pipeline import advance
    from ..discovery.explorer import evolve
    return {
        "experiment": lambda family, instrument, tf: run_experiment(family, instrument, tf, log=L),
        "validate": lambda strategy_id: {"result": str(advance(strategy_id, log=L))},
        "evolve": lambda generations=2, pop=6: {"children": evolve(generations=generations, pop=pop, log=L)},
    }


def drain_queue(j, budget_s: float = 50 * 60) -> dict:
    """Execute queued tasks (priority order, retries with backoff) within a time budget,
    deferring when the machine is busy (resource-aware scheduling)."""
    from ..services import queue
    from ..services.health import busy
    t0, n, deferred = time.time(), 0, ""
    handlers = _handlers()
    while not STOP.is_set() and time.time() - t0 < budget_s:
        deferred = busy()
        if deferred:
            L(f"[queue] deferring research: {deferred}"); break
        t = queue.run_one(handlers, log=L)
        if t is None:
            break
        n += 1
        if j:
            jobs.heartbeat(j["id"])
        HEARTBEAT_FILE.write_text(utcnow().isoformat())
    return {"tasks_run": n, "deferred": deferred}


def job_research():
    from ..services.coordinator import coordinate
    st = get_settings()
    with jobs.run_job("research_cycle") as j:
        if not j:
            return
        planned = coordinate(st["research"]["experiments_per_cycle"])
        ran = drain_queue(j)
        j["result"] = json.dumps({"experiments_queued": planned["experiments_queued"],
                                  "validations_queued": planned["validations_queued"], **ran})


def job_evolve():
    from ..services import queue
    with jobs.run_job("evolution") as j:
        if not j:
            return
        queue.enqueue("optimization", "evolve", {"generations": 2, "pop": 6}, dedup_key="evolve", priority=2.0)
        j["result"] = json.dumps(drain_queue(j))


def job_services():
    """Market analysis, data quality and portfolio construction (every 30 min)."""
    from ..services import market, quality, allocation
    with jobs.run_job("services") as j:
        if not j:
            return
        out = {}
        for name, fn in (("market_analysis", market.analyse_all), ("data_quality", quality.check),
                         ("portfolio_construction", allocation.compute)):
            try:
                r = fn(); out[name] = "ok"
                if name == "data_quality":
                    out["data_summary"] = r["summary"]
            except Exception as e:
                out[name] = f"error: {e!r}"; audit(name, "service_error", {"error": repr(e)})
        try:
            from ..services.health import snapshot
            h = snapshot()
            audit("health", "snapshot", {"processes": {k: v["alive"] for k, v in h["processes"].items()},
                                         "scheduler_ok": h["scheduler"]["ok"], "queue": h["queue"],
                                         "resources": h["resources"], "recent_errors": len(h["recent_errors"])})
            out["health"] = "ok"
        except Exception as e:
            out["health"] = f"error: {e!r}"
        j["result"] = json.dumps(out)


def job_verify():
    """Daily: BTCC spec monitor + independent verification of paper/qualified strategies."""
    from ..services import specmon, verifier
    with jobs.run_job("verification") as j:
        if not j:
            return
        sp = specmon.check(); vr = verifier.verify_all()
        j["result"] = json.dumps({"spec_blocked": sp["blocked"], "verified": len(vr["results"]),
                                  "failed": [r["strategy"] for r in vr["results"] if r["passed"] is False]})


def job_monitor():
    from ..paper.monitor import evaluate_paper
    with jobs.run_job("monitor") as j:
        if j:
            j["result"] = json.dumps(evaluate_paper(log=L))


def job_report():
    from .reports import daily_report
    with jobs.run_job("daily_report") as j:
        if j:
            j["result"] = daily_report()


def job_backup():
    from .backup import backup
    with jobs.run_job("backup") as j:
        if j:
            j["result"] = backup(keep=14)


def paper_loop():
    from ..paper.engine import tick
    while not STOP.is_set():
        st = get_settings()
        try:
            if not st["system"]["paused"]:
                ev = tick(log=L)
                if ev.get("fills") or ev.get("rejections"):
                    L(f"[paper] {ev}")
        except Exception as e:
            L(f"[paper] tick error: {e!r}")
        STOP.wait(st["paper"]["poll_seconds"])


def _stop_watch():
    while not STOP.is_set():
        if (VAR / "worker.stop").exists():
            STOP.set()
            # a long research job is mid-flight: exit now; the job ledger marks it abandoned and
            # the candidate resumes at its last completed stage on the next start
            time.sleep(10)
            release_lock("worker"); os._exit(0)
        time.sleep(1)


def main():
    setup_logging()
    if not acquire_lock("worker"):
        L("another NEXUS worker is already running; exiting"); return 1
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, lambda *_: STOP.set())
    L(f"NEXUS worker started pid={os.getpid()}")
    audit("orchestrator", "worker_start", {"pid": os.getpid()})
    jobs.recover_stale(log=L)
    from ..services import queue as _q
    _q.recover_stale(log=L, at_startup=True)
    threading.Thread(target=paper_loop, daemon=True, name="paper").start()
    threading.Thread(target=_stop_watch, daemon=True, name="stopwatch").start()
    cycles = 0
    try:
        while not STOP.is_set():
            if (VAR / "worker.stop").exists():
                STOP.set(); break
            HEARTBEAT_FILE.write_text(utcnow().isoformat())
            from ..data.sources import flush_health
            flush_health()
            st = get_settings()
            if not st["system"]["paused"]:
                r = st["research"]
                try:
                    if due("data_refresh", r["data_refresh_minutes"]):
                        job_data()
                    if due("monitor", 5):
                        job_monitor()
                    if due("services", 30):
                        job_services()
                    if due("research_cycle", r["cycle_minutes"]):
                        job_research(); cycles += 1
                        if cycles % max(1, r["evolution_every_n_cycles"]) == 0:
                            job_evolve()
                    if due("daily_report", 24 * 60):
                        job_report()
                    if due("backup", 24 * 60):
                        job_backup()
                    if due("verification", 24 * 60):
                        job_verify()
                except Exception as e:
                    L(f"[worker] scheduler error: {e!r}"); audit("orchestrator", "scheduler_error", {"error": repr(e)})
            STOP.wait(15)
    finally:
        audit("orchestrator", "worker_stop", {"pid": os.getpid()})
        release_lock("worker")
        L("NEXUS worker stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
