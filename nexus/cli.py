"""NEXUS system commands: init | download | start | stop | restart | check | backup | verify-backup [file|latest] |
restore [file|latest] |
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
    from .orchestrator.logrotate import rotate
    rotate(LOG_DIR / "supervisor.out.log")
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


def _get(path, timeout=5):
    try:
        with urllib.request.urlopen(f"http://{API_HOST}:{API_PORT}{path}", timeout=timeout) as r:
            return r.status, r.read()
    except Exception as e:
        return None, repr(e).encode()


def check() -> int:
    """Full status: backend, frontend, DB, scheduler, worker, ingestion, paper trading, last experiment,
    active jobs and latest errors. Exit code 0 only when every core component is healthy."""
    from .services.health import snapshot
    rows, ok = [], True
    def line(name, good, detail):
        nonlocal ok
        ok = ok and good is not False
        rows.append(f"  [{'OK ' if good else ('-- ' if good is None else 'BAD')}] {name:<16} {detail}")
    sup = running()
    line("supervisor", sup, f"pid {read_pid('supervisor')}" if sup else "NOT running (run START_NEXUS)")
    h = _api_ok(5)
    line("backend API", bool(h), f"http://{API_HOST}:{API_PORT}/api/health" if h else "NOT reachable")
    code, body = _get("/")
    line("frontend", code == 200 and b"<div id=\"root\"" in body, f"http://{API_HOST}:{API_PORT}/ (HTTP {code})")
    try:
        snap = snapshot(); db_ok = True
    except Exception as e:
        snap, db_ok = None, False; line("database", False, repr(e)[:120])
    if snap:
        line("database", db_ok, "ok")
        sch = snap["scheduler"]
        line("scheduler", sch["ok"], f"heartbeat {sch['heartbeat_age_s'] and round(sch['heartbeat_age_s'])}s ago")
        w = snap["processes"]["worker"]
        line("worker", w["alive"], f"pid {w['pid']}")
        ls = snap["last_success"]
        import datetime as _dt
        from .core.db import get_settings, utcnow
        st = get_settings(); dr = ls["data_refresh"]
        if dr is None:
            line("data ingestion", None, "not run yet" + (" (system paused)" if st["system"]["paused"] else " (first refresh pending)"))
        else:
            age = (utcnow() - _dt.datetime.fromisoformat(dr)).total_seconds() / 60
            limit = 3 * st["research"]["data_refresh_minutes"] + 30
            line("data ingestion", st["system"]["paused"] or age < limit, f"last refresh {dr} ({age:.0f} min ago)")
        pt = (h or {}).get("market_feed_age_s")
        line("paper trading", None if pt is None else pt < 300,
             f"live feed {round(pt)}s old" if pt is not None else "no live quotes yet")
        le = snap["last_experiment"]
        line("last experiment", None, f"#{le['id']} at {le['at']}" if le else "none yet")
        line("research cycle", None, f"last ok {ls['research_cycle']}; queue {snap['queue']}")
        line("backup", None, f"last ok {ls['backup']}")
        r = snap["resources"]
        line("resources", None, f"cpu {r.get('cpu_pct')}%  mem {r.get('mem_pct')}%  disk free {r['disk_free_gb']} GB")
        rows.append(f"  active jobs: {[j['name'] for j in snap['active_jobs']] or 'none'}")
        errs = snap["recent_errors"][:5] + [{"ts": j["at"], "actor": "job:" + j["name"], "event": "failed", "details": j["error"]} for j in snap["failed_jobs"][:3]]
        rows.append("  latest errors: " + ("none" if not errs else ""))
        for e in errs:
            rows.append(f"    {e['ts']} {e['actor']} {e['event']}: {str(e['details'])[:160]}")
    # risk configuration and live-trading state
    try:
        from .core.config import LIVE_TRADING_ENABLED
        from .core.db import get_settings as _gs
        r = _gs()["risk"]
        line("live trading", not LIVE_TRADING_ENABLED, "DISABLED (code constant; no order-placement code exists)"
             if not LIVE_TRADING_ENABLED else "ENABLED - this build must never do this")
        rows.append(f"  risk: {r['max_trade_risk']:.2%}/trade, {r['max_open_risk']:.2%} open, {r['max_daily_loss']:.0%} daily, "
                    f"{r['max_weekly_loss']:.0%} weekly, {r['max_drawdown_suspend']:.0%} drawdown suspension, "
                    f"{r['max_positions']} positions max")
        hist = history_check()
        line("research history", hist["ok"], hist["detail"])
    except Exception as e:
        line("research history", False, repr(e)[:150])
    print("NEXUS V3 status  (research & paper trading only; live trading DISABLED)")
    print("\n".join(rows))
    print("STATUS:", "HEALTHY" if ok else "DEGRADED")
    return 0 if ok else 1


HISTORY_TABLES = ("experiments", "graveyard", "stage_reports", "strategies", "hypotheses", "datasets", "audit_log")


def history_check() -> dict:
    """Research history must never shrink. Compares current row counts with the snapshot taken at the
    previous check (var/history_snapshot.json, kept across restarts) and updates the snapshot."""
    import datetime as _dt
    from sqlalchemy import text
    from .core.db import engine
    with engine().connect() as c:
        now = {t: c.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar() for t in HISTORY_TABLES}
    f = VAR / "history_snapshot.json"
    prev = json.loads(f.read_text()) if f.exists() else None
    shrunk = [t for t in HISTORY_TABLES if prev and now[t] < prev["counts"].get(t, 0)]
    if not shrunk:
        f.write_text(json.dumps({"at": _dt.datetime.now(_dt.timezone.utc).isoformat(), "counts": now,
                                 "first_seen": (prev or {}).get("first_seen") or _dt.datetime.now(_dt.timezone.utc).isoformat()}))
    d = f"{now['experiments']} experiments, {now['graveyard']} graveyard, {now['stage_reports']} stage reports"
    if prev:
        d += f" (previous check {prev['at'][:16]}: {prev['counts'].get('experiments')} experiments)"
    if shrunk:
        d = "HISTORY SHRANK in " + ", ".join(shrunk) + " - restore from backup (RESTORE_NEXUS.bat) and investigate; " + d
    return {"ok": not shrunk, "detail": d, "counts": now}


def download() -> int:
    """Initial / manual data download (same pipeline the worker runs every 30 minutes)."""
    from .core.db import engine
    from .data.pipeline import refresh_all
    engine()
    print("Downloading market data (first run: about 1 GB, 10-20 minutes). Progress follows.")
    res = refresh_all(log=print)
    print("download finished:", json.dumps(res, default=str)[:400])
    return 0


def init() -> int:
    """Create the database and import the committed research archive (idempotent)."""
    from .core.db import engine, session, Experiment
    from sqlalchemy import select, func
    from .orchestrator.archive import import_archive
    engine()
    arch = sorted((CODE_ROOT / "research_archive").glob("*/MANIFEST.json"))
    for m in arch:
        r = import_archive(m.parent)
        print(f"research archive {m.parent.name}: {r}")
    # every archived experiment must be present, unchanged (id + fingerprint + metrics)
    expected = {}
    for m in arch:
        f = m.parent / "experiments.jsonl"
        for line in f.read_text().splitlines():
            if line.strip():
                r = json.loads(line); expected[r["id"]] = (r["fingerprint"], r["metrics"])
    with session() as s:
        n = s.scalar(select(func.count()).select_from(Experiment))
        have = {e.id: (e.fingerprint, e.metrics) for e in s.scalars(select(Experiment).where(Experiment.id.in_(list(expected))))}
    missing = sorted(set(expected) - set(have))
    changed = sorted(i for i in expected if i in have and have[i] != expected[i])
    print(f"database ready; experiments on record: {n}; archived experiments: {len(expected)}, "
          f"present: {len(expected) - len(missing)}, missing: {len(missing)}, altered: {len(changed)}")
    if missing or changed:
        print(f"ARCHIVE CHECK FAILED: missing {missing[:10]} altered {changed[:10]}"); return 1
    print("ARCHIVE CHECK OK: every archived experiment is present and unchanged")
    return 0


def verify_backup(path: str) -> int:
    from .orchestrator.backup import verify, latest
    from pathlib import Path
    p = latest() if path == "latest" else Path(path)
    ok, why = verify(p)
    print(f"{p.name}: {'VALID' if ok else 'INVALID'} - {why}")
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
        # per-user Startup folder: no administrator rights needed, removable at any time
        from pathlib import Path
        startup = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
        f = startup / "NEXUS_V3_start.cmd"
        if install:
            startup.mkdir(parents=True, exist_ok=True)
            f.write_text(f'@echo off\r\ncd /d "{CODE_ROOT}"\r\ncall "{CODE_ROOT / "START_NEXUS.bat"}" auto\r\n')
            print(f"autostart installed: {f}")
        else:
            f.unlink(missing_ok=True); print("autostart removed")
        return 0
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
    if c == "verify-backup":
        return verify_backup(a[1] if len(a) > 1 else "latest")
    if c == "init":
        return init()
    if c == "download":
        return download()
    if c == "restore":
        return do_restore(a[1] if len(a) > 1 else "latest")
    if c in ("install-autostart", "uninstall-autostart"):
        return autostart(c == "install-autostart")
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main())
