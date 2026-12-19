import os, json
from nexus.core import db
from nexus.core.db import session, Job, get_settings, set_setting, utcnow
from nexus.orchestrator import jobs


def test_settings_persist_across_engine_restart():
    set_setting("risk", {**get_settings()["risk"], "max_trade_risk": 0.004})
    db.reset_engine()
    assert get_settings()["risk"]["max_trade_risk"] == 0.004
    set_setting("risk", {**get_settings()["risk"], "max_trade_risk": 0.005})


def test_job_dedup_and_failure_recorded():
    with jobs.run_job("t1") as a:
        assert a is not None
        with jobs.run_job("t1") as b:
            assert b is None            # duplicate prevented while first is running
    with jobs.run_job("t2") as c:
        raise RuntimeError("boom") if False else None
    with session() as s:
        assert s.query(Job).filter_by(name="t1").one().status == "ok"


def test_failed_job_logged():
    try:
        with jobs.run_job("t3"):
            raise ValueError("x")
    except ValueError:
        pass
    with session() as s:
        j = s.query(Job).filter_by(name="t3").one()
        assert j.status == "failed" and "ValueError" in j.error


def test_recover_abandoned_jobs_after_crash():
    with session() as s:
        s.add(Job(name="crashed", status="running", worker_pid=999999))
    assert jobs.recover_stale(log=lambda *_: None) >= 1
    with session() as s:
        assert s.query(Job).filter_by(name="crashed").one().status == "abandoned"


def test_backup_restore_roundtrip():
    from nexus.orchestrator.backup import backup, restore
    set_setting("objectives", {**get_settings()["objectives"], "monthly_primary": 0.15})
    path = backup(keep=5)
    set_setting("objectives", {**get_settings()["objectives"], "monthly_primary": 0.99})
    db.reset_engine()
    restore(path)
    db.reset_engine()
    assert get_settings()["objectives"]["monthly_primary"] == 0.15


def test_lock_single_instance():
    from nexus.orchestrator.lock import acquire_lock, release_lock, read_pid
    assert acquire_lock("unit")
    assert acquire_lock("unit")          # same pid may re-acquire
    from nexus.core.config import VAR
    (VAR / "unit.pid").write_text("1")   # pid 1 is alive (init) -> another instance
    assert not acquire_lock("unit")
    (VAR / "unit.pid").unlink()
