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


def job_research():
    from ..discovery.explorer import explore
    from ..validation.pipeline import advance
    st = get_settings()
    with jobs.run_job("research_cycle") as j:
        if not j:
            return
        cands = explore(st["research"]["experiments_per_cycle"], log=L)
        jobs.heartbeat(j["id"])
        with session() as s:   # also resume any candidates left mid-pipeline (e.g. after a crash)
            pending = [x.id for x in s.scalars(select(Strategy).where(Strategy.status == "candidate"))]
        for sid in pending:
            if STOP.is_set():
                break
            advance(sid, log=L); jobs.heartbeat(j["id"])
        j["result"] = json.dumps({"new_candidates": cands, "validated": pending})


def job_evolve():
    from ..discovery.explorer import evolve
    from ..validation.pipeline import advance
    with jobs.run_job("evolution") as j:
        if not j:
            return
        kids = evolve(generations=2, pop=6, log=L)
        for sid in kids:
            advance(sid, log=L); jobs.heartbeat(j["id"])
        j["result"] = json.dumps({"children": kids})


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
    threading.Thread(target=paper_loop, daemon=True, name="paper").start()
    threading.Thread(target=_stop_watch, daemon=True, name="stopwatch").start()
    cycles = 0
    try:
        while not STOP.is_set():
            if (VAR / "worker.stop").exists():
                STOP.set(); break
            HEARTBEAT_FILE.write_text(utcnow().isoformat())
            st = get_settings()
            if not st["system"]["paused"]:
                r = st["research"]
                try:
                    if due("data_refresh", r["data_refresh_minutes"]):
                        job_data()
                    if due("monitor", 5):
                        job_monitor()
                    if due("research_cycle", r["cycle_minutes"]):
                        job_research(); cycles += 1
                        if cycles % max(1, r["evolution_every_n_cycles"]) == 0:
                            job_evolve()
                    if due("daily_report", 24 * 60):
                        job_report()
                    if due("backup", 24 * 60):
                        job_backup()
                except Exception as e:
                    L(f"[worker] scheduler error: {e!r}")
            STOP.wait(15)
    finally:
        audit("orchestrator", "worker_stop", {"pid": os.getpid()})
        release_lock("worker")
        L("NEXUS worker stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
