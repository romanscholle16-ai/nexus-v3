"""Watchdog supervisor: keeps the API server and the worker alive, restarting them on failure
with exponential backoff. Stops cleanly when var/STOP exists. Single instance."""
from __future__ import annotations
import os, subprocess, sys, time
from ..core.config import VAR, LOG_DIR, API_HOST, API_PORT, CODE_ROOT
from .lock import acquire_lock, release_lock, read_pid, pid_alive

STOP_FILE = VAR / "STOP"


def _spawn(name: str, args: list[str]) -> subprocess.Popen:
    from .logrotate import rotate
    rotate(LOG_DIR / f"{name}.out.log")
    out = open(LOG_DIR / f"{name}.out.log", "ab")
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    p = subprocess.Popen([sys.executable, *args], cwd=str(CODE_ROOT), stdout=out, stderr=subprocess.STDOUT, **kw)
    (VAR / f"{name}.pid").write_text(str(p.pid))
    return p


def _log(msg):
    from .logrotate import rotate
    rotate(LOG_DIR / "supervisor.log")
    with open(LOG_DIR / "supervisor.log", "a") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")


def main():
    if not acquire_lock("supervisor"):
        print("supervisor already running"); return 1
    STOP_FILE.unlink(missing_ok=True)
    specs = {"api": ["-m", "uvicorn", "nexus.api.app:app", "--host", API_HOST, "--port", str(API_PORT), "--log-level", "warning"],
             "worker": ["-m", "nexus.orchestrator.worker"]}
    procs: dict[str, subprocess.Popen | None] = {k: None for k in specs}
    backoff = {k: 1.0 for k in specs}; next_try = {k: 0.0 for k in specs}; restarts = {k: 0 for k in specs}
    _log(f"supervisor started pid={os.getpid()}")
    try:
        while not STOP_FILE.exists():
            for name, args in specs.items():
                p = procs[name]
                if p is not None and p.poll() is None:
                    if time.time() - getattr(p, "_started", time.time()) > 300:
                        backoff[name] = 1.0      # stable for 5 min -> reset backoff
                    continue
                if p is not None:
                    _log(f"{name} exited with code {p.returncode}; restart in {backoff[name]:.0f}s")
                    procs[name] = None; next_try[name] = time.time() + backoff[name]
                    backoff[name] = min(backoff[name] * 2, 300); restarts[name] += 1
                if time.time() >= next_try[name]:
                    if name == "worker" and pid_alive(read_pid("worker")):
                        continue        # a worker started outside the supervisor is still alive
                    procs[name] = _spawn(name, args); procs[name]._started = time.time()
                    _log(f"started {name} pid={procs[name].pid} (restarts so far: {restarts[name]})")
            time.sleep(2)
    finally:
        _log("stop requested; shutting down children")
        (VAR / "worker.stop").write_text("1")
        deadline = time.time() + 20
        for name, p in procs.items():
            if p is None:
                continue
            if name == "api":
                p.terminate()
        while time.time() < deadline and any(p and p.poll() is None for p in procs.values()):
            time.sleep(0.5)
        for p in procs.values():
            if p and p.poll() is None:
                p.kill()
        (VAR / "worker.stop").unlink(missing_ok=True)
        for n in ("api",):
            (VAR / f"{n}.pid").unlink(missing_ok=True)
        STOP_FILE.unlink(missing_ok=True)
        release_lock("supervisor")
        _log("supervisor stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
