"""NEXUS system commands: start | stop | restart | check | backup | restore [file|latest] |
install-autostart | uninstall-autostart. Used by the *_NEXUS.bat / .sh wrappers."""
from __future__ import annotations
import json, os, subprocess, sys, time
import urllib.request
from .core.config import VAR, API_HOST, API_PORT, CODE_ROOT, LOG_DIR
from .orchestrator.lock import read_pid, pid_alive


def _api_ok(timeout=2) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://{API_HOST}:{API_PORT}/api/health", timeout=timeout) as r:
            return json.loads(r.read())
    except Exception:
        return None


def running() -> bool:
    return pid_alive(read_pid("supervisor"))


def start(wait=45) -> int:
    if running():
        print(f"NEXUS already running (supervisor pid {read_pid('supervisor')}). Dashboard: http://{API_HOST}:{API_PORT}/")
        return 0
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        exe = sys.executable.replace("python.exe", "pythonw.exe") if sys.executable.endswith("python.exe") else sys.executable
    else:
        kw["start_new_session"] = True
        exe = sys.executable
    out = open(LOG_DIR / "supervisor.out.log", "ab")
    subprocess.Popen([exe, "-m", "nexus.orchestrator.supervisor"], cwd=str(CODE_ROOT), stdout=out, stderr=subprocess.STDOUT,
                     stdin=subprocess.DEVNULL, close_fds=True, **kw)
    t0 = time.time()
    while time.time() - t0 < wait:
        if _api_ok():
            print(f"NEXUS started. Dashboard: http://{API_HOST}:{API_PORT}/")
            return 0
        time.sleep(1)
    print("NEXUS start timed out waiting for the API; see var/logs/"); return 1


def stop(wait=40) -> int:
    pid = read_pid("supervisor")
    if not pid_alive(pid):
        print("NEXUS is not running"); _cleanup_orphans(); return 0
    (VAR / "STOP").write_text("1")
    t0 = time.time()
    while time.time() - t0 < wait and pid_alive(pid):
        time.sleep(1)
    if pid_alive(pid):
        import psutil
        for c in psutil.Process(pid).children(recursive=True):
            c.kill()
        psutil.Process(pid).kill()
    _cleanup_orphans()
    print("NEXUS stopped"); return 0


def _cleanup_orphans():
    import psutil
    for n in ("worker", "api"):
        pid = read_pid(n)
        if pid_alive(pid):
            try:
                psutil.Process(pid).terminate(); psutil.Process(pid).wait(10)
            except Exception:
                pass
    for n in ("STOP", "worker.stop"):
        (VAR / n).unlink(missing_ok=True)


def check() -> int:
    h = _api_ok(5)
    sup = running()
    print(f"supervisor: {'running pid ' + str(read_pid('supervisor')) if sup else 'NOT running'}")
    if not h:
        print("API: NOT reachable"); return 1
    print(f"API: ok   dashboard http://{API_HOST}:{API_PORT}/")
    print(f"worker running: {h['worker_running']}  heartbeat age: {h['worker_heartbeat_age_s']}s  feed age: {h['market_feed_age_s']}s")
    print(f"database ok: {h['database_ok']}  candidates queued: {h['research_queue_candidates']}")
    print(f"last research cycle: {h['last_research_cycle']}  last data refresh: {h['last_data_refresh']}  last backup: {h['last_backup']}")
    print(f"running jobs: {[j['name'] for j in h['running_jobs']]}  recent failures: {len(h['recent_failed_jobs'])}")
    ok = sup and h["worker_running"] and h["database_ok"]
    print("STATUS:", "HEALTHY" if ok else "DEGRADED")
    return 0 if ok else 1


def do_backup() -> int:
    from .orchestrator.backup import backup
    print("backup written:", backup(keep=14)); return 0


def do_restore(path: str) -> int:
    from .orchestrator.backup import restore
    was = running()
    if was:
        print("stopping NEXUS for restore..."); stop()
    print(restore(path))
    if was:
        start()
    return 0


def autostart(install: bool) -> int:
    if os.name == "nt":
        bat = CODE_ROOT / "START_NEXUS.bat"
        cmd = (["schtasks", "/Create", "/TN", "NEXUS_V3", "/TR", f'"{bat}"', "/SC", "ONLOGON", "/RL", "LIMITED", "/F"]
               if install else ["schtasks", "/Delete", "/TN", "NEXUS_V3", "/F"])
        return subprocess.call(cmd)
    line = f"@reboot cd {CODE_ROOT} && {CODE_ROOT}/scripts/start_nexus.sh >/dev/null 2>&1"
    cur = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout if _has("crontab") else ""
    lines = [l for l in cur.splitlines() if "start_nexus.sh" not in l]
    if install:
        lines.append(line)
    if not _has("crontab"):
        print("crontab not available; add this to your init system:", line); return 1
    subprocess.run(["crontab", "-"], input="\n".join(lines) + "\n", text=True)
    print("autostart", "installed" if install else "removed"); return 0


def _has(cmd):
    from shutil import which
    return which(cmd) is not None


def main(argv=None) -> int:
    a = (argv or sys.argv[1:]) or ["check"]
    c = a[0]
    if c == "start":
        return start()
    if c == "stop":
        return stop()
    if c == "restart":
        stop(); return start()
    if c == "check":
        return check()
    if c == "backup":
        return do_backup()
    if c == "restore":
        return do_restore(a[1] if len(a) > 1 else "latest")
    if c in ("install-autostart", "uninstall-autostart"):
        return autostart(c == "install-autostart")
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main())
