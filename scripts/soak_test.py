"""Long-running stability test against a running NEXUS instance.
Samples process memory/CPU, heartbeats, API latency, restarts and errors every --interval seconds
for --minutes, then writes a JSON report (var/reports/soak_<ts>.json) and exits non-zero on failure.
Usage: python scripts/soak_test.py --minutes 60 --interval 30"""
from __future__ import annotations
import argparse, json, sys, time, urllib.request, datetime as dt, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import psutil
from nexus.core.config import API_HOST, API_PORT, REPORT_DIR
from nexus.orchestrator.lock import read_pid, pid_alive


def get(path, timeout=10):
    t = time.time()
    with urllib.request.urlopen(f"http://{API_HOST}:{API_PORT}{path}", timeout=timeout) as r:
        return json.loads(r.read()), (time.time() - t) * 1000


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--minutes", type=float, default=60); ap.add_argument("--interval", type=float, default=30)
    a = ap.parse_args()
    samples, failures, pids0 = [], [], {n: read_pid(n) for n in ("supervisor", "api", "worker")}
    out = REPORT_DIR / f"soak_{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%SZ}.json"
    end = time.time() + a.minutes * 60
    while time.time() < end:
        row = {"t": dt.datetime.now(dt.timezone.utc).isoformat()}
        try:
            snap, lat = get("/api/system"); row["api_ms"] = round(lat, 1)
            row["heartbeat_age_s"] = snap["scheduler"]["heartbeat_age_s"]
            row["queue"] = snap["queue"]; row["n_errors"] = len(snap["recent_errors"])
            for n in ("supervisor", "api", "worker"):
                pid = read_pid(n)
                row[f"{n}_pid"] = pid
                if pid_alive(pid):
                    p = psutil.Process(pid); row[f"{n}_rss_mb"] = round(p.memory_info().rss / 2**20, 1)
            if not snap["scheduler"]["ok"]:
                failures.append({"t": row["t"], "issue": "scheduler heartbeat stale"})
        except Exception as e:
            failures.append({"t": row["t"], "issue": f"API unreachable: {e!r}"})
        samples.append(row)
        _report(samples, failures, pids0, a, out, final=False)   # partial report survives interruption
        time.sleep(a.interval)
    return _report(samples, failures, pids0, a, out, final=True)


def _report(samples, failures, pids0, a, out, final):
    def growth(k):
        v = [s[k] for s in samples if k in s]
        return round(v[-1] - v[0], 1) if len(v) > 1 else None
    pids1 = {n: read_pid(n) for n in ("supervisor", "api", "worker")}
    rep = {"minutes_planned": a.minutes, "complete": final, "samples": len(samples),
           "elapsed_minutes": round(len(samples) * a.interval / 60, 1), "failures": failures,
           "process_restarts": {n: pids0[n] != pids1[n] for n in pids0},
           "rss_growth_mb": {n: growth(f"{n}_rss_mb") for n in ("supervisor", "api", "worker")},
           "api_ms_max": max((s.get("api_ms", 0) for s in samples), default=None),
           "passed": not failures and pids0["supervisor"] == pids1["supervisor"], "series": samples}
    out.write_text(json.dumps(rep, indent=1))
    if final:
        print(json.dumps({k: v for k, v in rep.items() if k != "series"}, indent=1)); print("report:", out)
    return 0 if rep["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
