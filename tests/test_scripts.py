"""Integration test of START/CHECK/BACKUP/RESTORE/RESTART/STOP + watchdog restart, in a sandbox home.
The sandbox starts PAUSED so the worker does not hit external networks."""
import json, os, subprocess, sys, tempfile, time, urllib.request, pathlib, sqlite3
import psutil, pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _env(home, port):
    e = dict(os.environ)
    e.update(NEXUS_HOME=home, NEXUS_DATABASE_URL=f"sqlite:///{home}/var/nexus.db", NEXUS_PORT=str(port))
    return e


def cli(env, *args, timeout=120):
    return subprocess.run([sys.executable, "-m", "nexus.cli", *args], cwd=ROOT, env=env, capture_output=True,
                          text=True, timeout=timeout)


def pid(home, name):
    try:
        return int(pathlib.Path(home, "var", f"{name}.pid").read_text())
    except Exception:
        return None


def test_lifecycle():
    home = tempfile.mkdtemp(prefix="nexus_sys_"); port = 8799
    env = _env(home, port)
    # pre-seed paused state
    subprocess.run([sys.executable, "-c", "from nexus.core.db import set_setting, get_settings;"
                    "s=get_settings()['system']; s['paused']=True; set_setting('system', s)"], cwd=ROOT, env=env, check=True)
    try:
        r = cli(env, "start"); assert r.returncode == 0, r.stdout + r.stderr
        assert "already running" in cli(env, "start").stdout            # no duplicate instances
        time.sleep(4)
        r = cli(env, "check"); assert r.returncode == 0, r.stdout
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/overview") as resp:
            assert json.loads(resp.read())["paused"] is True
        # watchdog: kill the worker, supervisor must restart it
        w1 = pid(home, "worker"); psutil.Process(w1).kill()
        t0 = time.time(); w2 = None
        while time.time() - t0 < 30:
            w2 = pid(home, "worker")
            if w2 and w2 != w1 and psutil.pid_exists(w2):
                break
            time.sleep(1)
        assert w2 and w2 != w1, "worker was not restarted"
        # backup while running, then restore (CLI stops/restarts around restore)
        r = cli(env, "backup"); assert r.returncode == 0 and "backup written" in r.stdout
        r = cli(env, "restore", "latest", timeout=200); assert r.returncode == 0, r.stdout + r.stderr
        assert "restored" in r.stdout
        r = cli(env, "restart", timeout=200); assert r.returncode == 0, r.stdout + r.stderr
        time.sleep(3)
        assert cli(env, "check").returncode == 0
        # state survived restart
        con = sqlite3.connect(f"{home}/var/nexus.db")
        assert json.loads(con.execute("select value from settings where key='system'").fetchone()[0])["paused"] is True
    finally:
        r = cli(env, "stop", timeout=120)
    assert "stopped" in r.stdout or "not running" in r.stdout
    time.sleep(2)
    for n in ("supervisor", "worker", "api"):
        p = pid(home, n)
        assert not (p and psutil.pid_exists(p) and psutil.Process(p).status() != psutil.STATUS_ZOMBIE), f"{n} still alive"
    assert cli(env, "check").returncode == 1
