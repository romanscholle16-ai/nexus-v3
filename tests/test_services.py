import datetime as dt
from nexus.core.db import engine, session, Task, utcnow
from nexus.services import queue


def setup_module(_):
    engine()


def test_dedup_and_priority():
    a = queue.enqueue("t", "k1", {"x": 1}, "dk-a", priority=1.0)
    assert a and queue.enqueue("t", "k1", {"x": 1}, "dk-a") is None   # duplicate refused
    b = queue.enqueue("t", "k1", {"x": 2}, "dk-b", priority=9.0)
    got = queue.claim(["k1"])
    assert got["id"] == b                                                 # highest priority first
    queue.complete(b, {"ok": 1}); queue.complete(queue.claim(["k1"])["id"], {})


def test_retry_backoff_then_dead():
    tid = queue.enqueue("t", "boom", {}, "dk-boom", max_attempts=2)
    calls = []
    def h():
        calls.append(1); raise RuntimeError("fail")
    t = queue.run_one({"boom": h}, kinds=["boom"], log=lambda *_: None)
    assert t["status"] == "queued"                      # retried later, with backoff
    with session() as s:
        row = s.get(Task, tid); assert row.not_before > utcnow(); row.not_before = utcnow() - dt.timedelta(seconds=1)
    t = queue.run_one({"boom": h}, kinds=["boom"], log=lambda *_: None)
    assert t["status"] == "dead" and len(calls) == 2
    with session() as s:
        assert s.get(Task, tid).status == "dead"        # never deleted
    assert queue.enqueue("t", "boom", {}, "dk-boom") is not None   # dead tasks do not block re-planning


def test_crash_recovery_requeues():
    tid = queue.enqueue("t", "crash", {}, "dk-crash", max_attempts=3)
    queue.claim(["crash"])                               # worker "dies" while running
    assert queue.recover_stale(log=lambda *_: None, at_startup=True) >= 1
    with session() as s:
        assert s.get(Task, tid).status == "queued"
    t = queue.run_one({"crash": lambda: "done"}, kinds=["crash"])
    assert t["status"] == "done"


def test_unknown_handler_fails_safely():
    queue.enqueue("t", "nohandler", {}, "dk-nh", max_attempts=1)
    t = queue.run_one({}, kinds=["nohandler"], log=lambda *_: None)
    assert t["status"] == "dead"


def test_resource_aware_deferral(monkeypatch):
    from nexus.services import health
    monkeypatch.setattr(health, "resources", lambda: {"cpu_pct": 99.0, "mem_avail_mb": 9000, "disk_free_gb": 50})
    assert "cpu" in health.busy()
    monkeypatch.setattr(health, "resources", lambda: {"cpu_pct": 5.0, "mem_avail_mb": 100, "disk_free_gb": 50})
    assert "memory" in health.busy()
    monkeypatch.setattr(health, "resources", lambda: {"cpu_pct": 5.0, "mem_avail_mb": 9000, "disk_free_gb": 50})
    assert health.busy() == ""


def test_regime_multiplier_direction():
    from nexus.services.coordinator import _regime_mult
    assert _regime_mult("ema_trend", "trend_lowvol") > 1 > _regime_mult("ema_trend", "range_lowvol")
    assert _regime_mult("zscore_reversion", "range_highvol") > 1 > _regime_mult("zscore_reversion", "trend_highvol")
    assert _regime_mult("ema_trend", None) == 1.0


def test_health_snapshot_shape():
    from nexus.services.health import snapshot
    snap = snapshot()
    for k in ("processes", "scheduler", "last_success", "active_jobs", "queue", "recent_errors", "resources"):
        assert k in snap


def test_spec_monitor_never_marks_verified():
    from nexus.services.specmon import check
    r = check(do_probe=False)
    assert set(r["blocked"]) == {x["symbol"] for x in r["instruments"]}   # nothing verified without a source
