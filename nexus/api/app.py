"""NEXUS REST API + static dashboard. Read-mostly; the only writes are settings and pause/resume."""
from __future__ import annotations
import datetime as dt, json, os, time
from pathlib import Path
import psutil
from fastapi import FastAPI, HTTPException, Body
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, func, desc, or_, text
from ..core.config import CODE_ROOT, VAR, LIVE_TRADING_ENABLED
from ..core.db import (session, engine, Strategy, Experiment, StageReport, Graveyard, Hypothesis, PaperAccount,
                       PaperPosition, PaperOrder, PaperSignal, EquitySnapshot, Quote, Job, AuditLog, Dataset,
                       get_settings, set_setting, audit, utcnow)
from ..backtest.metrics import json_safe
from ..specs.specs import spec_document, get_spec, all_symbols
from ..orchestrator.lock import read_pid, pid_alive

app = FastAPI(title="NEXUS V3", version="3.0.0")
_cache: dict = {}


import threading
_locks: dict = {}
_locks_guard = threading.Lock()


def cached(key, ttl, fn):
    """TTL cache with single-flight: concurrent misses for one key wait for a single computation
    instead of each starting its own (prevents pile-ups of slow requests holding DB connections)."""
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    with _locks_guard:
        lk = _locks.setdefault(key, threading.Lock())
    with lk:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        v = fn(); _cache[key] = (time.time(), v); return v


def _j(x):
    return json.loads(x) if isinstance(x, str) and x else (x or {})


def _strategy_row(s: Strategy) -> dict:
    return {"id": s.id, "name": s.name, "family": s.family, "instrument": s.instrument, "portfolio": s.portfolio,
            "timeframe": s.timeframe, "style": s.style, "params": _j(s.params), "stage": s.stage, "status": s.status,
            "compat_score": s.compat_score, "summary": _j(s.summary), "parent_id": s.parent_id,
            "created_at": s.created_at.isoformat(), "updated_at": s.updated_at.isoformat()}


def _equity_series(pf: str | None):
    with session() as s:
        q = select(EquitySnapshot).order_by(EquitySnapshot.ts)
        if pf:
            q = q.where(EquitySnapshot.portfolio == pf)
        rows = list(s.scalars(q))
    if not rows:
        return []
    import pandas as pd
    df = pd.DataFrame([(r.ts, r.portfolio, r.equity) for r in rows], columns=["ts", "pf", "eq"])
    piv = df.pivot_table(index=pd.to_datetime(df.ts).dt.floor("5min"), columns="pf", values="eq", aggfunc="last").ffill().dropna()
    tot = piv.sum(axis=1)
    return [[k.isoformat(), float(v)] for k, v in tot.items()]


def _perf(series: list, start: float) -> dict:
    import pandas as pd
    if not series:
        return {"current_equity": None, "note": "no paper trading history yet"}
    s = pd.Series([v for _, v in series], index=pd.to_datetime([k for k, _ in series]))
    monthly = pd.concat([pd.Series([start], index=[s.index[0] - pd.Timedelta(seconds=1)]), s.resample("ME").last()]).pct_change().dropna()
    dd = 1 - s / s.cummax()
    return {"current_equity": float(s.iloc[-1]), "total_growth": float(s.iloc[-1] / start - 1),
            "monthly_returns": {k.strftime("%Y-%m"): float(v) for k, v in monthly.items()},
            "current_month_return": float(monthly.iloc[-1]) if len(monthly) else 0.0,
            "avg_monthly_return": float(monthly.mean()) if len(monthly) else 0.0,
            "max_drawdown": float(dd.max()), "current_drawdown": float(dd.iloc[-1]),
            "since": s.index[0].isoformat()}


@app.get("/api/overview")
def overview():
    st = get_settings()
    start = st["account"]["starting_balance"]
    series = _equity_series(None)
    perf = _perf(series, start)
    four_weeks = utcnow() - dt.timedelta(days=28)
    with session() as s:
        counts = dict(s.execute(select(Strategy.status, func.count()).group_by(Strategy.status)).all())
        n_exp = s.scalar(select(func.count()).select_from(Experiment))
        trades_4w = s.scalar(select(func.count()).select_from(PaperPosition).where(PaperPosition.opened_at >= four_weeks))
        closed = list(s.scalars(select(PaperPosition).where(PaperPosition.is_open == False)))
    wins = [p for p in closed if (p.pnl_net or 0) > 0]
    return json_safe({
        "starting_balance": start, "currency": st["account"]["currency"], "performance": perf,
        "objectives": st["objectives"], "equity_curve": series[-1500:],
        "strategies": {"qualified": counts.get("qualified", 0), "paper": counts.get("paper", 0),
                       "candidates": counts.get("candidate", 0), "rejected": counts.get("rejected", 0),
                       "suspended": counts.get("suspended", 0)},
        "experiments": n_exp, "weekly_trade_frequency": trades_4w / 4.0,
        "paper": {"closed_trades": len(closed), "win_rate": len(wins) / len(closed) if closed else None,
                  "net_pnl": sum((p.pnl_net or 0) for p in closed)},
        "health": health_summary(), "live_trading_enabled": LIVE_TRADING_ENABLED, "paused": st["system"]["paused"],
        "disclaimer": "Simulated research results only. Objectives are targets, not expectations; fills are simulated."})


def _session_status(now: dt.datetime | None = None) -> dict:
    from zoneinfo import ZoneInfo
    ny = (now or dt.datetime.now(dt.timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    mins = ny.hour * 60 + ny.minute
    open_ = ny.weekday() < 5 and 570 <= mins < 960
    return {"new_york_time": ny.strftime("%a %H:%M"), "cash_session_open": open_,
            "note": "US cash session 09:30-16:00 ET (exchange holidays not modelled in this indicator)"}


@app.get("/api/markets/{portfolio}")
def markets(portfolio: str):
    if portfolio not in ("crypto", "index"):
        raise HTTPException(404)
    st = get_settings()
    out = []
    with session() as s:
        for sym in st["markets"][portfolio]:
            q = s.get(Quote, sym)
            strats = list(s.scalars(select(Strategy).where(Strategy.instrument == sym, Strategy.status != "rejected")
                                    .order_by(desc(Strategy.stage), desc(Strategy.id)).limit(10)))
            n_rej = s.scalar(select(func.count()).select_from(Strategy).where(Strategy.instrument == sym, Strategy.status == "rejected"))
            by_tf = dict(s.execute(select(Experiment.timeframe, func.count()).where(Experiment.instrument == sym).group_by(Experiment.timeframe)).all())
            pos = list(s.scalars(select(PaperPosition).where(PaperPosition.instrument == sym, PaperPosition.is_open == True)))
            closed = list(s.scalars(select(PaperPosition).where(PaperPosition.instrument == sym, PaperPosition.is_open == False)))
            sigs = list(s.scalars(select(PaperSignal).join(Strategy, Strategy.id == PaperSignal.strategy_id)
                                  .where(Strategy.instrument == sym).order_by(desc(PaperSignal.id)).limit(10)))
        spec = get_spec(sym)
        out.append({"instrument": sym,
                    "quote": None if q is None else {"bid": q.bid, "ask": q.ask, "last": q.last, "funding_rate": q.funding_rate,
                                                     "regime": q.regime, "volatility": q.volatility, "ts": q.ts.isoformat(), "source": q.source},
                    "strategies": [_strategy_row(x) for x in strats], "rejected_count": n_rej, "experiments_by_timeframe": by_tf,
                    "open_positions": [_pos_row(p) for p in pos], "paper_closed_trades": len(closed),
                    "paper_net_pnl": sum((p.pnl_net or 0) for p in closed),
                    "recent_signals": [{"strategy_id": x.strategy_id, "bar_ts": x.bar_ts.isoformat(), "signal": x.signal, "action": x.action} for x in sigs],
                    "spec": {"version": spec.version, "financing": spec.financing, "funding": spec.funding,
                             "verification": spec.verification()}})
    res = {"portfolio": portfolio, "instruments": out}
    if portfolio == "index":
        res["session"] = _session_status()
    return json_safe(res)


def _pos_row(p: PaperPosition) -> dict:
    return {"id": p.id, "strategy_id": p.strategy_id, "instrument": p.instrument, "side": p.side, "qty": p.qty,
            "entry_price": p.entry_price, "stop_price": p.stop_price, "take_profit": p.take_profit,
            "risk_amount": p.risk_amount, "margin": p.margin, "fees_paid": p.fees_paid, "carry_paid": p.carry_paid,
            "is_open": p.is_open, "exit_price": p.exit_price, "pnl_net": p.pnl_net,
            "opened_at": p.opened_at.isoformat(), "closed_at": p.closed_at.isoformat() if p.closed_at else None}


@app.get("/api/strategies")
def strategies(status: str | None = None, portfolio: str | None = None, instrument: str | None = None,
               family: str | None = None, q: str | None = None, limit: int = 200, offset: int = 0):
    with session() as s:
        qq = select(Strategy)
        if status:
            qq = qq.where(Strategy.status == status)
        if portfolio:
            qq = qq.where(Strategy.portfolio == portfolio)
        if instrument:
            qq = qq.where(Strategy.instrument == instrument)
        if family:
            qq = qq.where(Strategy.family == family)
        if q:
            qq = qq.where(or_(Strategy.name.contains(q), Strategy.params.contains(q)))
        total = s.scalar(select(func.count()).select_from(qq.subquery()))
        rows = list(s.scalars(qq.order_by(desc(Strategy.stage), desc(Strategy.id)).offset(offset).limit(limit)))
    return {"total": total, "items": [_strategy_row(r) for r in rows]}


@app.get("/api/strategies/{sid}")
def strategy(sid: int):
    with session() as s:
        st = s.get(Strategy, sid)
        if not st:
            raise HTTPException(404)
        reps = list(s.scalars(select(StageReport).where(StageReport.strategy_id == sid).order_by(StageReport.stage, StageReport.id)))
        exp = s.get(Experiment, st.experiment_id)
        grave = s.scalars(select(Graveyard).where(Graveyard.strategy_id == sid)).first()
    return json_safe({"strategy": _strategy_row(st),
                      "stage_reports": [{"stage": r.stage, "name": r.name, "passed": r.passed, "details": _j(r.details),
                                         "created_at": r.created_at.isoformat()} for r in reps],
                      "experiment": _exp_row(exp) if exp else None,
                      "graveyard": {"failed_stage": grave.failed_stage, "reason": grave.reason} if grave else None})


def _exp_row(e: Experiment) -> dict:
    return {"id": e.id, "hypothesis_id": e.hypothesis_id, "family": e.family, "instrument": e.instrument,
            "timeframe": e.timeframe, "style": e.style, "params": _j(e.params), "dataset_id": e.dataset_id,
            "train": [e.train_start.isoformat(), e.train_end.isoformat()], "valid_end": e.valid_end.isoformat(),
            "holdout_end": e.holdout_end.isoformat(), "execution_assumptions": _j(e.execution_assumptions),
            "origin": e.origin, "metrics": _j(e.metrics), "status": e.status, "rejection_reason": e.rejection_reason,
            "created_at": e.created_at.isoformat()}


@app.get("/api/experiments")
def experiments(limit: int = 100, offset: int = 0, status: str | None = None, family: str | None = None,
                instrument: str | None = None, timeframe: str | None = None):
    with session() as s:
        qq = select(Experiment)
        for col, v in ((Experiment.status, status), (Experiment.family, family), (Experiment.instrument, instrument),
                       (Experiment.timeframe, timeframe)):
            if v:
                qq = qq.where(col == v)
        total = s.scalar(select(func.count()).select_from(qq.subquery()))
        rows = list(s.scalars(qq.order_by(desc(Experiment.id)).offset(offset).limit(limit)))
    return json_safe({"total": total, "items": [_exp_row(r) for r in rows]})


@app.get("/api/graveyard")
def graveyard(limit: int = 200, offset: int = 0, stage: int | None = None):
    with session() as s:
        qq = select(Graveyard)
        if stage is not None:
            qq = qq.where(Graveyard.failed_stage == stage)
        total = s.scalar(select(func.count()).select_from(qq.subquery()))
        rows = list(s.scalars(qq.order_by(desc(Graveyard.id)).offset(offset).limit(limit)))
        by_stage = dict(s.execute(select(Graveyard.failed_stage, func.count()).group_by(Graveyard.failed_stage)).all())
    return {"total": total, "by_stage": by_stage,
            "items": [{"id": g.id, "family": g.family, "instrument": g.instrument, "timeframe": g.timeframe,
                       "params": _j(g.params), "failed_stage": g.failed_stage, "reason": g.reason,
                       "strategy_id": g.strategy_id, "created_at": g.created_at.isoformat()} for g in rows]}


@app.get("/api/lab")
def lab():
    from ..validation.pipeline import STAGE_NAMES
    with session() as s:
        stage_counts = dict(s.execute(select(Strategy.stage, func.count()).where(Strategy.status != "rejected").group_by(Strategy.stage)).all())
        hyps = list(s.scalars(select(Hypothesis).order_by(desc(Hypothesis.n_experiments))))
        recent = list(s.scalars(select(Strategy).order_by(desc(Strategy.id)).limit(20)))
        running = list(s.scalars(select(Job).where(Job.status == "running")))
        exp_status = dict(s.execute(select(Experiment.status, func.count()).group_by(Experiment.status)).all())
        by_style = [list(r) for r in s.execute(select(Experiment.style, Experiment.status, func.count()).group_by(Experiment.style, Experiment.status)).all()]
    return {"stage_names": STAGE_NAMES, "active_by_stage": stage_counts, "experiment_status": exp_status,
            "by_style": by_style,
            "hypotheses": [{"id": h.id, "family": h.family, "statement": h.statement, "n_experiments": h.n_experiments,
                            "n_passed_stage1": h.n_passed_stage1} for h in hyps],
            "recent_strategies": [_strategy_row(x) for x in recent],
            "running_jobs": [{"name": j.name, "started_at": j.started_at.isoformat()} for j in running]}


@app.get("/api/portfolio/{name}")
def portfolio(name: str):
    if name not in ("crypto", "index", "combined"):
        raise HTTPException(404)
    from ..portfolio.portfolio import portfolio_report, market_correlation
    st = get_settings()
    rep = cached(f"pf:{name}", 600, lambda: portfolio_report(None if name == "combined" else name))
    insts = st["markets"]["crypto"] + st["markets"]["index"] if name == "combined" else st["markets"][name]
    corr = cached(f"mc:{name}", 3600, lambda: market_correlation(insts))
    with session() as s:
        accs = {a.portfolio: {"starting_balance": a.starting_balance, "cash": a.cash, "peak_equity": a.peak_equity,
                              "suspended": a.suspended, "suspend_reason": a.suspend_reason} for a in s.scalars(select(PaperAccount))}
        pos = list(s.scalars(select(PaperPosition).where(PaperPosition.is_open == True)))
    exposure = {}
    for p in pos:
        if name != "combined" and p.portfolio != name:
            continue
        exposure.setdefault(p.instrument, 0.0)
        exposure[p.instrument] += p.side * p.qty * p.entry_price * get_spec(p.instrument).contract_size
    paper_series = _equity_series(None if name == "combined" else name)
    start = st["account"]["starting_balance"] * (1 if name == "combined" else st["account"]["allocation"][name])
    return json_safe({"name": name, "allocation": st["account"]["allocation"], "backtest_portfolio": rep,
                      "market_correlation": corr, "paper_accounts": accs, "exposure_notional": exposure,
                      "paper_performance": _perf(paper_series, start), "paper_equity_curve": paper_series[-1500:]})


@app.get("/api/market-monitor")
def market_monitor():
    with session() as s:
        qs = list(s.scalars(select(Quote)))
        sigs = list(s.scalars(select(PaperSignal).where(PaperSignal.signal != 0).order_by(desc(PaperSignal.id)).limit(30)))
    rows = []
    for q in qs:
        spread_bps = ((q.ask - q.bid) / ((q.ask + q.bid) / 2) * 1e4) if (q.bid and q.ask) else None
        rows.append({"instrument": q.instrument, "bid": q.bid, "ask": q.ask, "last": q.last, "spread_bps": spread_bps,
                     "funding_rate": q.funding_rate, "volatility": q.volatility, "regime": q.regime,
                     "source": q.source, "ts": q.ts.isoformat(), "age_seconds": (utcnow() - q.ts).total_seconds()})
    return json_safe({"quotes": rows, "active_signals": [{"strategy_id": x.strategy_id, "bar_ts": x.bar_ts.isoformat(),
                                                          "signal": x.signal, "action": x.action} for x in sigs],
                      "index_session": _session_status()})


@app.get("/api/paper")
def paper(limit: int = 100):
    with session() as s:
        accs = list(s.scalars(select(PaperAccount)))
        pos = list(s.scalars(select(PaperPosition).order_by(desc(PaperPosition.id)).limit(limit)))
        orders = list(s.scalars(select(PaperOrder).order_by(desc(PaperOrder.id)).limit(limit)))
    return json_safe({"accounts": [{"portfolio": a.portfolio, "starting_balance": a.starting_balance, "cash": a.cash,
                                    "peak_equity": a.peak_equity, "suspended": a.suspended, "suspend_reason": a.suspend_reason} for a in accs],
                      "positions": [_pos_row(p) for p in pos],
                      "orders": [{"id": o.id, "strategy_id": o.strategy_id, "instrument": o.instrument, "side": o.side,
                                  "qty": o.qty, "order_type": o.order_type, "intent": o.intent, "expected_price": o.expected_price,
                                  "fill_price": o.fill_price, "filled_qty": o.filled_qty, "bid": o.bid, "ask": o.ask,
                                  "fee": o.fee, "status": o.status, "reason": o.reason, "simulated": o.simulated,
                                  "created_at": o.created_at.isoformat()} for o in orders]})


def health_summary() -> dict:
    wpid, spid = read_pid("worker"), read_pid("supervisor")
    hb = VAR / "worker.heartbeat"
    hb_age = (utcnow() - dt.datetime.fromisoformat(hb.read_text())).total_seconds() if hb.exists() else None
    with session() as s:
        q = s.scalars(select(Quote).where(Quote.source.contains("okx")).order_by(desc(Quote.ts))).first()
    feed_age = (utcnow() - q.ts).total_seconds() if q else None
    return {"worker_running": pid_alive(wpid), "supervisor_running": pid_alive(spid),
            "worker_heartbeat_age_s": hb_age, "market_feed_age_s": feed_age,
            "status": "ok" if pid_alive(wpid) and (hb_age is not None and hb_age < 120) else "degraded"}


@app.get("/api/health")
def health():
    from ..orchestrator.jobs import last_success
    db_ok = True
    try:
        with engine().connect() as c:
            c.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    with session() as s:
        running = list(s.scalars(select(Job).where(Job.status == "running")))
        failed = list(s.scalars(select(Job).where(Job.status.in_(["failed", "abandoned"])).order_by(desc(Job.id)).limit(20)))
        jobs_by = [list(r) for r in s.execute(select(Job.name, Job.status, func.count()).group_by(Job.name, Job.status)).all()]
        pending = s.scalar(select(func.count()).select_from(Strategy).where(Strategy.status == "candidate"))
        exp_failed = s.scalar(select(func.count()).select_from(Experiment).where(Experiment.status == "rejected"))
    procs = []
    for name in ("supervisor", "worker", "api"):
        pid = read_pid(name)
        if pid_alive(pid):
            p = psutil.Process(pid)
            procs.append({"name": name, "pid": pid, "cpu_percent": p.cpu_percent(interval=0.05),
                          "rss_mb": p.memory_info().rss / 1e6, "started": dt.datetime.fromtimestamp(p.create_time()).isoformat()})
        else:
            procs.append({"name": name, "pid": pid, "running": False})
    du = psutil.disk_usage(str(VAR))
    return json_safe({**health_summary(), "database_ok": db_ok, "processes": procs,
                      "running_jobs": [{"name": j.name, "started_at": j.started_at.isoformat(), "pid": j.worker_pid} for j in running],
                      "recent_failed_jobs": [{"name": j.name, "status": j.status, "error": j.error[:500],
                                              "finished_at": j.finished_at.isoformat() if j.finished_at else None} for j in failed],
                      "job_counts": jobs_by, "research_queue_candidates": pending, "rejected_experiments": exp_failed,
                      "last_research_cycle": (lambda x: x.isoformat() if x else None)(last_success("research_cycle")),
                      "last_data_refresh": (lambda x: x.isoformat() if x else None)(last_success("data_refresh")),
                      "last_backup": (lambda x: x.isoformat() if x else None)(last_success("backup")),
                      "system": {"cpu_percent": psutil.cpu_percent(interval=0.1), "memory_percent": psutil.virtual_memory().percent,
                                 "disk_free_gb": du.free / 1e9},
                      "agents_note": "Runtime work is done by local worker jobs (no AI agents run after deployment)."})


@app.get("/api/specs")
def specs():
    return {"document": spec_document(), "verification": {s: get_spec(s).verification() for s in all_symbols()}}


@app.get("/api/data/datasets")
def datasets(kind: str = "clean"):
    with session() as s:
        rows = list(s.scalars(select(Dataset).where(Dataset.kind == kind).order_by(Dataset.instrument, Dataset.resolution, desc(Dataset.version))))
    latest = {}
    for r in rows:
        latest.setdefault((r.instrument, r.data_type, r.resolution), r)
    return json_safe({"items": [{"id": r.id, "source": r.source, "instrument": r.instrument, "data_type": r.data_type,
                                 "resolution": r.resolution, "rows": r.rows, "version": r.version,
                                 "start": r.start_ts.isoformat() if r.start_ts else None, "end": r.end_ts.isoformat() if r.end_ts else None,
                                 "validation_status": r.validation_status, "quality": _j(r.quality_report),
                                 "sha256": r.sha256, "retrieved_at": r.retrieved_at.isoformat()} for r in latest.values()]})


@app.get("/api/settings")
def settings_get():
    return get_settings()


RISK_CEILINGS = {k: v for k, v in __import__("nexus.core.config", fromlist=["DEFAULT_SETTINGS"]).DEFAULT_SETTINGS["risk"].items()
                 if k != "correlation_threshold"}


def _check_risk(value: dict) -> None:
    """Risk settings may be tightened from the dashboard but never loosened beyond the mandated limits."""
    for k, cap in RISK_CEILINGS.items():
        if k in value and float(value[k]) > cap:
            raise HTTPException(400, f"risk.{k}={value[k]} exceeds the mandated maximum {cap}; risk can only be reduced")
        if k in value and float(value[k]) <= 0:
            raise HTTPException(400, f"risk.{k} must be positive")
    if "correlation_threshold" in value and not 0 < float(value["correlation_threshold"]) <= 0.7:
        raise HTTPException(400, "correlation_threshold must be in (0, 0.7] (a higher value would loosen the cluster limit)")


@app.put("/api/settings/{key}")
def settings_put(key: str, value=Body(...)):
    if key == "risk":
        if not isinstance(value, dict):
            raise HTTPException(400, "risk settings must be an object")
        _check_risk(value)
        value = {**get_settings()["risk"], **value}
    try:
        set_setting(key, value)
    except KeyError:
        raise HTTPException(400, f"unknown settings key {key}")
    _cache.clear()
    return get_settings()


@app.post("/api/control/{action}")
def control(action: str):
    if action not in ("pause", "resume"):
        raise HTTPException(400)
    sysset = get_settings()["system"]; sysset["paused"] = action == "pause"
    set_setting("system", sysset); audit("api", action, {})
    return {"paused": sysset["paused"]}


# ---------------- services / agents / admin ----------------
@app.get("/api/system")
def system_snapshot():
    from ..services.health import snapshot
    return json_safe(snapshot())


@app.get("/api/agents")
def agents(limit: int = 60):
    from ..services import SERVICES
    from ..core.db import Task
    with session() as s:
        last = {}
        for name in SERVICES:
            a = s.scalars(select(AuditLog).where(AuditLog.actor == name).order_by(desc(AuditLog.id))).first()
            last[name] = {"ts": a.ts.isoformat(), "event": a.event, "details": _j(a.details)} if a else None
        counts = {}
        for svc, st_, n in s.execute(select(Task.service, Task.status, func.count()).group_by(Task.service, Task.status)).all():
            counts.setdefault(svc, {})[st_] = n
        tasks = list(s.scalars(select(Task).order_by(desc(Task.id)).limit(limit)))
        acts = list(s.scalars(select(AuditLog).where(AuditLog.actor.in_(list(SERVICES) + ["validator", "evolution", "orchestrator", "paper", "specs"]))
                              .order_by(desc(AuditLog.id)).limit(limit)))
    # services that are stages of the pipeline report through the validator/evolution actors
    alias = {"development": "validator", "anti_overfitting": "validator", "regime_detection": "market_analysis",
             "optimization": "evolution", "discovery": "evolution", "risk": "paper"}
    with session() as s:
        for k, a in alias.items():
            if last.get(k) is None:
                x = s.scalars(select(AuditLog).where(AuditLog.actor == a).order_by(desc(AuditLog.id))).first()
                last[k] = {"ts": x.ts.isoformat(), "event": x.event, "details": _j(x.details), "via": a} if x else None
    return json_safe({
        "services": [{"name": n, "role": d, "last_activity": last.get(n), "tasks": counts.get(n, {})} for n, d in SERVICES.items()],
        "tasks": [{"id": t.id, "service": t.service, "kind": t.kind, "payload": _j(t.payload), "status": t.status,
                   "priority": t.priority, "attempts": t.attempts, "max_attempts": t.max_attempts,
                   "created_at": t.created_at.isoformat(), "finished_at": t.finished_at.isoformat() if t.finished_at else None,
                   "result": t.result[:300], "error": t.error[:300]} for t in tasks],
        "activity": [{"ts": a.ts.isoformat(), "actor": a.actor, "event": a.event, "details": _j(a.details)} for a in acts],
        "note": "Services are deterministic local Python processes; no AI model or paid API is used after deployment."})


@app.get("/api/data/health")
def data_health():
    from ..services.quality import check
    return json_safe(cached("dq", 60, lambda: check(record=False)))   # read-only: the worker records checks


@app.get("/api/regimes")
def regimes():
    from ..core.db import MarketRegime
    with session() as s:
        rows = list(s.scalars(select(MarketRegime).order_by(desc(MarketRegime.bar_ts)).limit(500)))
    latest = {}
    for r in rows:
        latest.setdefault((r.instrument, r.timeframe), r)
    return json_safe({"current": [{"instrument": r.instrument, "timeframe": r.timeframe, "bar_ts": r.bar_ts.isoformat(),
                                   "regime": r.regime, "adx": r.adx, "vol_pct": r.vol_pct, "trend_dir": r.trend_dir,
                                   "ret_20": r.ret_20} for r in latest.values()]})


@app.get("/api/research/plan")
def research_plan(limit: int = 20):
    from ..services.coordinator import plan
    return json_safe({"plan": cached(f"plan:{limit}", 120, lambda: plan(limit))})


@app.get("/api/risk")
def risk_state():
    from ..paper.engine import _equity, _period_start
    from ..risk.risk import limit_breaches
    st = get_settings(); lim = st["risk"]
    with session() as s:
        quotes = {q.instrument: {"bid": q.bid, "ask": q.ask} for q in s.scalars(select(Quote)) if q.bid and q.ask}
        out = []
        for acc in s.scalars(select(PaperAccount)):
            eq, open_risk, margin = _equity(s, acc.portfolio, quotes)
            d0 = _period_start(s, acc.portfolio, "day", eq); w0 = _period_start(s, acc.portfolio, "week", eq)
            npos = s.scalar(select(func.count()).select_from(PaperPosition).where(PaperPosition.portfolio == acc.portfolio,
                                                                                  PaperPosition.is_open == True))
            out.append({"portfolio": acc.portfolio, "equity": eq, "peak_equity": acc.peak_equity,
                        "drawdown": (acc.peak_equity - eq) / acc.peak_equity if acc.peak_equity else 0,
                        "daily_loss": max(0.0, (d0 - eq) / d0) if d0 else 0, "weekly_loss": max(0.0, (w0 - eq) / w0) if w0 else 0,
                        "open_risk": open_risk / eq if eq else 0, "margin_used": margin / eq if eq else 0,
                        "open_positions": npos, "suspended": acc.suspended, "suspend_reason": acc.suspend_reason,
                        "breaches": limit_breaches(eq, acc.peak_equity, d0, w0, lim)})
    return json_safe({"limits": lim, "ceilings": RISK_CEILINGS, "portfolios": out,
                      "live_trading_enabled": LIVE_TRADING_ENABLED})


@app.post("/api/paper/{portfolio}/resume")
def paper_resume(portfolio: str, body: dict = Body(...)):
    """Manual review after a drawdown suspension. Requires typing 'RESUME <portfolio>' and a review note.
    The high-water mark is re-based to current equity (recorded in the audit log with the old value);
    risk limits are unchanged."""
    if body.get("confirm") != f"RESUME {portfolio}" or len((body.get("note") or "").strip()) < 10:
        raise HTTPException(400, f"confirm must equal 'RESUME {portfolio}' and note (>=10 chars) must explain the review")
    from ..paper.engine import _equity
    with session() as s:
        acc = s.get(PaperAccount, portfolio)
        if acc is None:
            raise HTTPException(404)
        if not acc.suspended:
            raise HTTPException(400, "portfolio is not suspended")
        quotes = {q.instrument: {"bid": q.bid, "ask": q.ask} for q in s.scalars(select(Quote)) if q.bid and q.ask}
        eq, _, _ = _equity(s, portfolio, quotes)
        old = {"peak_equity": acc.peak_equity, "reason": acc.suspend_reason}
        acc.suspended = False; acc.suspend_reason = ""; acc.peak_equity = eq
    audit("api", "portfolio_resumed", {"portfolio": portfolio, "previous": old, "new_peak": eq, "note": body["note"]})
    return {"portfolio": portfolio, "resumed": True, "new_peak_equity": eq}


@app.get("/api/specs/admin")
def specs_admin():
    from ..specs.specs import CRITICAL_FIELDS
    rows = []
    for sym in all_symbols():
        sp = get_spec(sym); v = sp.verification()
        rows.append({"symbol": sym, "portfolio": sp.portfolio, "version": sp.version, "verification": v,
                     "fields": {f: sp.raw.get(f) for f in CRITICAL_FIELDS}})
    with session() as s:
        last = s.scalars(select(AuditLog).where(AuditLog.actor == "btcc_execution").order_by(desc(AuditLog.id))).first()
    return json_safe({"instruments": rows, "critical_fields": CRITICAL_FIELDS,
                      "last_monitor_check": {"ts": last.ts.isoformat(), **_j(last.details)} if last else None,
                      "workflow": "Open the official BTCC page, copy the exact text, submit value + https://www.btcc.com/... URL + quote. "
                                  "Each submission appends a new immutable spec version; nothing is overwritten."})


@app.post("/api/specs/{symbol}/verify")
def specs_verify(symbol: str, body: dict = Body(...)):
    from ..specs.specs import record_verification, CRITICAL_FIELDS
    if symbol not in all_symbols():
        raise HTTPException(404, "unknown symbol")
    updates = body.get("updates") or {}
    bad = [f for f in updates if f not in CRITICAL_FIELDS and f not in ("max_qty", "spread_bps")]
    if not updates or bad:
        raise HTTPException(400, f"updates required; unknown fields {bad}")
    try:
        ver = record_verification(symbol, updates, verified_by=(body.get("verified_by") or "dashboard")[:64])
    except ValueError as e:
        raise HTTPException(400, str(e))
    _cache.clear()
    return {"symbol": symbol, "new_version": ver, "verification": get_spec(symbol).verification()}


@app.get("/api/audit")
def audit_log(limit: int = 200):
    with session() as s:
        rows = list(s.scalars(select(AuditLog).order_by(desc(AuditLog.id)).limit(limit)))
    return [{"ts": r.ts.isoformat(), "actor": r.actor, "event": r.event, "details": _j(r.details)} for r in rows]


DIST = CODE_ROOT / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404)
    idx = DIST / "index.html"
    if idx.exists():
        return FileResponse(idx)
    return JSONResponse({"message": "NEXUS API running; dashboard not built (run: cd frontend && npm run build)"})
