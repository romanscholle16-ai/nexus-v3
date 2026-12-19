"""Failure-scenario tests: corrupt backups, source outages, BTCC unavailable, DB interruption,
interrupted work, duplicate jobs, insufficient balance and missing/unverified specs."""
import json, sqlite3, zipfile
import pytest
import requests
from nexus.core import db
from nexus.core.db import session, get_settings, set_setting, Strategy, StageReport, SourceHealth


def setup_module(_):
    db.engine()


# ---------- backups ----------
def _tamper(src, dst, fn):
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst, "w") as zo:
        for n in zi.namelist():
            zo.writestr(n, fn(n, zi.read(n)))


def test_backup_has_verified_manifest():
    from nexus.orchestrator.backup import backup, verify
    p = backup(keep=5)
    with zipfile.ZipFile(p) as z:
        man = json.loads(z.read("MANIFEST.json"))
    assert man["database"]["integrity_check"] == "ok" and "experiments" in man["database"]["row_counts"]
    ok, why = verify(p); assert ok, why


@pytest.mark.parametrize("kind", ["garbage", "truncated", "db_bytes_changed", "not_sqlite"])
def test_corrupt_backup_refused_and_live_db_untouched(tmp_path, kind):
    from nexus.orchestrator.backup import backup, restore, verify
    set_setting("objectives", {**get_settings()["objectives"], "monthly_primary": 0.15})
    good = backup(keep=5)
    bad = tmp_path / f"bad_{kind}.zip"
    if kind == "garbage":
        bad.write_bytes(b"this is not a zip file at all")
    elif kind == "truncated":
        bad.write_bytes(open(good, "rb").read()[:2000])
    elif kind == "db_bytes_changed":
        def flip(n, b):
            if n != "nexus.db":
                return b
            b = bytearray(b); b[len(b) // 2] ^= 0xFF; return bytes(b)
        _tamper(good, bad, flip)
    else:
        _tamper(good, bad, lambda n, b: b"hello" * 100 if n == "nexus.db" else (b if n != "MANIFEST.json" else b"{}"))
    ok, why = verify(bad)
    assert not ok, why
    set_setting("objectives", {**get_settings()["objectives"], "monthly_primary": 0.33})
    with pytest.raises(ValueError):
        restore(str(bad))
    db.reset_engine()
    assert get_settings()["objectives"]["monthly_primary"] == 0.33     # nothing was replaced


# ---------- network / sources ----------
def test_internet_outage_recorded_and_raised(monkeypatch):
    from nexus.data import sources
    monkeypatch.setattr(sources.time, "sleep", lambda *_: None)
    def down(*a, **k):
        raise requests.ConnectionError("network unreachable")
    monkeypatch.setattr(sources.requests, "get", down)
    for _ in range(2):
        with pytest.raises(requests.RequestException):
            sources._get("https://data.example-outage.test/x", retries=2)
    sources.flush_health()
    with session() as s:
        h = s.get(SourceHealth, "data.example-outage.test")
    assert h.consecutive_failures >= 2 and "unreachable" in h.last_error


def test_rate_limit_then_recovery(monkeypatch):
    from nexus.data import sources
    monkeypatch.setattr(sources.time, "sleep", lambda *_: None)
    calls = {"n": 0}
    class R:
        def __init__(self, code): self.status_code = code; self.headers = {"Retry-After": "1"}
        def raise_for_status(self):
            if self.status_code >= 400: raise requests.HTTPError(str(self.status_code))
    def flaky(*a, **k):
        calls["n"] += 1
        return R(429 if calls["n"] == 1 else 200)
    monkeypatch.setattr(sources.requests, "get", flaky)
    assert sources._get("https://ratelimited.test/x").status_code == 200
    sources.flush_health()
    with session() as s:
        assert s.get(SourceHealth, "ratelimited.test").consecutive_failures == 0


def test_btcc_unavailable_changes_nothing(monkeypatch):
    from nexus.services import specmon
    from nexus.specs.specs import get_spec
    before = get_spec("BTCUSDT").version
    class R: status_code = 403
    monkeypatch.setattr(specmon.requests, "get", lambda *a, **k: R())
    res = specmon.check()
    assert all(not s["reachable"] for s in res["sources"])
    assert get_spec("BTCUSDT").version == before and "BTCUSDT" in res["blocked"]


# ---------- database ----------
def test_database_interruption_reported_by_health(monkeypatch):
    from fastapi.testclient import TestClient
    from nexus.api import app as appmod
    class Boom:
        def connect(self): raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(appmod, "engine", lambda: Boom())
    r = TestClient(appmod.app).get("/api/health")
    assert r.status_code == 200 and r.json()["database_ok"] is False


def test_failed_transaction_rolls_back():
    with pytest.raises(RuntimeError):
        with session() as s:
            s.add(SourceHealth(host="rollback.test", ok_count=1, fail_count=0, consecutive_failures=0))
            raise RuntimeError("crash mid-transaction")
    with session() as s:
        assert s.get(SourceHealth, "rollback.test") is None


# ---------- jobs / workers ----------
def test_duplicate_job_not_started():
    from nexus.orchestrator import jobs
    with jobs.run_job("dup-test") as a:
        assert a is not None
        with jobs.run_job("dup-test") as b:
            assert b is None


def test_interrupted_task_resumes_after_restart():
    from nexus.services import queue
    tid = queue.enqueue("discovery", "experiment-x", {"n": 1}, "dk-interrupt")
    queue.claim(["experiment-x"])                       # worker killed here
    queue.recover_stale(log=lambda *_: None, at_startup=True)
    t = queue.run_one({"experiment-x": lambda n: n + 1}, kinds=["experiment-x"])
    assert t["id"] == tid and t["status"] == "done" and t["result"] == 2


# ---------- risk ----------
def test_insufficient_balance_rejected_never_upsized(flat_spec):
    from nexus.risk.risk import size_position
    from nexus.backtest.costs import CostModel
    cm = CostModel(flat_spec.taker_fee, flat_spec.maker_fee, flat_spec.spread_bps, 2.0)
    r = size_position(5.0, 0.005, 60000.0, 1200.0, 1, flat_spec, cm, 10.0, 0.5)
    assert r.qty == 0 and "never increased" in r.reason
    r = size_position(0.0, 0.005, 60000.0, 1200.0, 1, flat_spec, cm, 10.0, 0.5)
    assert r.qty == 0


# ---------- specs ----------
def test_unknown_symbol_spec_raises():
    from nexus.specs.specs import get_spec
    with pytest.raises(KeyError):
        get_spec("DOGEUSDT")


def test_unverified_specs_block_final_qualification():
    from nexus.paper.monitor import final_qualification
    with session() as s:
        st = Strategy(experiment_id=1, name="t", family="ema_trend", instrument="BTCUSDT", portfolio="crypto", timeframe="1h",
                      style="swing", params="{}", fingerprint="fq-test", stage=11, status="paper")
        s.add(st); s.flush(); sid = st.id
        for k in range(1, 12):
            s.add(StageReport(strategy_id=sid, stage=k, name=f"s{k}", passed=True, details="{}"))
    final_qualification(sid, log=lambda *_: None)
    with session() as s:
        assert s.get(Strategy, sid).status == "paper"                     # NOT qualified
        r = s.query(StageReport).filter_by(strategy_id=sid, stage=12).one()
        assert not r.passed and "not verified" in json.loads(r.details)["reason"]


def test_source_health_inside_open_transaction_does_not_block():
    """Regression: recording source health while the caller holds a write transaction must not
    wait on the caller's own SQLite lock."""
    import time
    from nexus.data import sources
    t0 = time.time()
    with session() as s:
        s.add(SourceHealth(host="outer-txn.test", ok_count=0, fail_count=0, consecutive_failures=0)); s.flush()
        sources._health("https://inner.test/x", True, 5.0)
    assert time.time() - t0 < 2
    assert sources.flush_health() >= 1
    with session() as s:
        assert s.get(SourceHealth, "inner.test").ok_count == 1
