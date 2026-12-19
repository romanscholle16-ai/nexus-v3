"""Persistence layer (SQLAlchemy). SQLite by default (WAL), PostgreSQL via NEXUS_DATABASE_URL."""
from __future__ import annotations
import json, datetime as dt
from contextlib import contextmanager
from sqlalchemy import (create_engine, event, String, Integer, Float, Text, DateTime, Boolean,
                        ForeignKey, UniqueConstraint, Index, select)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from .config import DATABASE_URL, DEFAULT_SETTINGS


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


class Dataset(Base):
    """A raw immutable file or a cleaned, versioned dataset. Provenance lives here."""
    __tablename__ = "datasets"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))           # raw | clean
    source: Mapped[str] = mapped_column(String(64))
    instrument: Mapped[str] = mapped_column(String(32))
    data_type: Mapped[str] = mapped_column(String(32))      # ohlcv | funding | bookticker
    resolution: Mapped[str] = mapped_column(String(8), default="")
    timezone: Mapped[str] = mapped_column(String(16), default="UTC")
    path: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    rows: Mapped[int] = mapped_column(Integer, default=0)
    start_ts: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    end_ts: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    parent_ids: Mapped[str] = mapped_column(Text, default="[]")
    validation_status: Mapped[str] = mapped_column(String(16), default="pending")
    quality_report: Mapped[str] = mapped_column(Text, default="{}")
    retrieved_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (Index("ix_ds_lookup", "kind", "instrument", "data_type", "resolution"),)


class Hypothesis(Base):
    __tablename__ = "hypotheses"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    family: Mapped[str] = mapped_column(String(64))
    statement: Mapped[str] = mapped_column(Text)
    priority: Mapped[float] = mapped_column(Float, default=1.0)
    n_experiments: Mapped[int] = mapped_column(Integer, default=0)
    n_passed_stage1: Mapped[int] = mapped_column(Integer, default=0)


class Experiment(Base):
    """Every backtest ever run (registry for multiple-testing accounting). Never deleted."""
    __tablename__ = "experiments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hypothesis_id: Mapped[str] = mapped_column(String(64))
    family: Mapped[str] = mapped_column(String(64))
    instrument: Mapped[str] = mapped_column(String(32))
    timeframe: Mapped[str] = mapped_column(String(8))
    style: Mapped[str] = mapped_column(String(16))
    params: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    dataset_id: Mapped[int] = mapped_column(Integer)
    train_start: Mapped[dt.datetime] = mapped_column(DateTime)
    train_end: Mapped[dt.datetime] = mapped_column(DateTime)
    valid_end: Mapped[dt.datetime] = mapped_column(DateTime)
    holdout_end: Mapped[dt.datetime] = mapped_column(DateTime)
    execution_assumptions: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(16), default="explore")  # explore | evolve
    metrics: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(16), default="run")
    rejection_reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


class Strategy(Base):
    """A candidate that passed initial screening. Definitions are immutable once created."""
    __tablename__ = "strategies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    experiment_id: Mapped[int] = mapped_column(ForeignKey("experiments.id"))
    parent_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    name: Mapped[str] = mapped_column(String(128))
    family: Mapped[str] = mapped_column(String(64))
    instrument: Mapped[str] = mapped_column(String(32))
    portfolio: Mapped[str] = mapped_column(String(16))      # crypto | index
    timeframe: Mapped[str] = mapped_column(String(8))
    style: Mapped[str] = mapped_column(String(16))
    params: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    stage: Mapped[int] = mapped_column(Integer, default=1)  # highest stage passed
    status: Mapped[str] = mapped_column(String(16), default="candidate")
    # candidate | paper | qualified | rejected | suspended
    compat_score: Mapped[float] = mapped_column(Float, default=0.0)
    summary: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


class StageReport(Base):
    __tablename__ = "stage_reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    strategy_id: Mapped[int] = mapped_column(ForeignKey("strategies.id"), index=True)
    stage: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(64))
    passed: Mapped[bool] = mapped_column(Boolean)
    details: Mapped[str] = mapped_column(Text)
    exception_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


class Graveyard(Base):
    __tablename__ = "graveyard"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    family: Mapped[str] = mapped_column(String(64))
    instrument: Mapped[str] = mapped_column(String(32))
    timeframe: Mapped[str] = mapped_column(String(8))
    params: Mapped[str] = mapped_column(Text)
    failed_stage: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)
    strategy_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


class PaperAccount(Base):
    __tablename__ = "paper_accounts"
    portfolio: Mapped[str] = mapped_column(String(16), primary_key=True)
    starting_balance: Mapped[float] = mapped_column(Float)
    cash: Mapped[float] = mapped_column(Float)
    peak_equity: Mapped[float] = mapped_column(Float)
    suspended: Mapped[bool] = mapped_column(Boolean, default=False)
    suspend_reason: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


class PaperSignal(Base):
    __tablename__ = "paper_signals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    strategy_id: Mapped[int] = mapped_column(Integer, index=True)
    bar_ts: Mapped[dt.datetime] = mapped_column(DateTime)
    signal: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(32))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (UniqueConstraint("strategy_id", "bar_ts", name="uq_sig"),)


class PaperOrder(Base):
    __tablename__ = "paper_orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    strategy_id: Mapped[int] = mapped_column(Integer, index=True)
    portfolio: Mapped[str] = mapped_column(String(16))
    instrument: Mapped[str] = mapped_column(String(32))
    side: Mapped[int] = mapped_column(Integer)
    qty: Mapped[float] = mapped_column(Float)
    order_type: Mapped[str] = mapped_column(String(8))
    intent: Mapped[str] = mapped_column(String(8))           # open | close
    expected_price: Mapped[float] = mapped_column(Float)
    fill_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    filled_qty: Mapped[float] = mapped_column(Float, default=0.0)
    bid: Mapped[float | None] = mapped_column(Float, nullable=True)
    ask: Mapped[float | None] = mapped_column(Float, nullable=True)
    fee: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(16))  # filled | partial | rejected | unfilled
    reason: Mapped[str] = mapped_column(Text, default="")
    simulated: Mapped[bool] = mapped_column(Boolean, default=True)  # always True: never real fills
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


class PaperPosition(Base):
    __tablename__ = "paper_positions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    strategy_id: Mapped[int] = mapped_column(Integer, index=True)
    portfolio: Mapped[str] = mapped_column(String(16))
    instrument: Mapped[str] = mapped_column(String(32))
    side: Mapped[int] = mapped_column(Integer)
    qty: Mapped[float] = mapped_column(Float)
    entry_price: Mapped[float] = mapped_column(Float)
    stop_price: Mapped[float] = mapped_column(Float)
    take_profit: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_amount: Mapped[float] = mapped_column(Float)
    margin: Mapped[float] = mapped_column(Float)
    fees_paid: Mapped[float] = mapped_column(Float, default=0.0)
    carry_paid: Mapped[float] = mapped_column(Float, default=0.0)
    last_carry_ts: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    is_open: Mapped[bool] = mapped_column(Boolean, default=True)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    pnl_net: Mapped[float | None] = mapped_column(Float, nullable=True)
    opened_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    bars_held: Mapped[int] = mapped_column(Integer, default=0)


class EquitySnapshot(Base):
    __tablename__ = "equity_snapshots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    portfolio: Mapped[str] = mapped_column(String(16), index=True)
    ts: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    equity: Mapped[float] = mapped_column(Float)
    cash: Mapped[float] = mapped_column(Float)
    open_risk: Mapped[float] = mapped_column(Float, default=0.0)
    margin_used: Mapped[float] = mapped_column(Float, default=0.0)


class Quote(Base):
    __tablename__ = "quotes"
    instrument: Mapped[str] = mapped_column(String(32), primary_key=True)
    source: Mapped[str] = mapped_column(String(32))
    bid: Mapped[float | None] = mapped_column(Float, nullable=True)
    ask: Mapped[float | None] = mapped_column(Float, nullable=True)
    last: Mapped[float | None] = mapped_column(Float, nullable=True)
    funding_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    regime: Mapped[str] = mapped_column(String(32), default="")
    volatility: Mapped[float | None] = mapped_column(Float, nullable=True)
    ts: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


class Job(Base):
    """Persistent job ledger: scheduling, dedup (unique running per name), recovery."""
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16))  # running | ok | failed | abandoned
    started_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    heartbeat_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    worker_pid: Mapped[int] = mapped_column(Integer, default=0)
    result: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, index=True)
    actor: Mapped[str] = mapped_column(String(32))
    event: Mapped[str] = mapped_column(String(64))
    details: Mapped[str] = mapped_column(Text, default="")


_engine = None
_Session = None


def engine():
    global _engine, _Session
    if _engine is None:
        kw = {"pool_size": 10, "max_overflow": 20, "pool_timeout": 60, "pool_pre_ping": True}
        if DATABASE_URL.startswith("sqlite"):
            kw["connect_args"] = {"check_same_thread": False, "timeout": 30}
        _engine = create_engine(DATABASE_URL, future=True, **kw)
        if DATABASE_URL.startswith("sqlite"):
            @event.listens_for(_engine, "connect")
            def _pragma(conn, _):
                c = conn.cursor(); c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA synchronous=NORMAL"); c.close()
        Base.metadata.create_all(_engine)
        _migrate(_engine)
        _Session = sessionmaker(_engine, expire_on_commit=False)
    return _engine


def _migrate(eng) -> list[str]:
    """Additive schema migration: create missing tables (create_all) and add columns that newer versions
    define but an existing database lacks. Never drops or rewrites data. Returns the columns added."""
    from sqlalchemy import inspect as _inspect, text as _text
    added = []
    insp = _inspect(eng)
    for t in Base.metadata.sorted_tables:
        if not insp.has_table(t.name):
            continue
        have = {c["name"] for c in insp.get_columns(t.name)}
        for c in t.columns:
            if c.name in have:
                continue
            ddl_type = c.type.compile(dialect=eng.dialect)
            default = ""
            if c.default is not None and getattr(c.default, "is_scalar", False):
                dv = c.default.arg
                default = f" DEFAULT {int(dv) if isinstance(dv, bool) else repr(dv) if isinstance(dv, str) else dv}"
            with eng.begin() as conn:
                conn.execute(_text(f'ALTER TABLE "{t.name}" ADD COLUMN "{c.name}" {ddl_type}{default}'))
            added.append(f"{t.name}.{c.name}")
    if added:
        try:
            with eng.begin() as conn:
                conn.execute(_text("CREATE TABLE IF NOT EXISTS schema_migrations (ts TEXT, change TEXT)"))
                for a_ in added:
                    conn.execute(_text("INSERT INTO schema_migrations VALUES (datetime('now'), :c)"), {"c": a_})
        except Exception:
            pass
    return added


def reset_engine():
    global _engine, _Session
    if _engine is not None:
        _engine.dispose()
    _engine = None; _Session = None


@contextmanager
def session():
    engine()
    s = _Session()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback(); raise
    finally:
        s.close()


# Mandated risk ceilings (the original NEXUS directive): 0.5% per trade, 1.5% open, 2% daily, 4% weekly,
# 8% drawdown suspension. Stored settings can tighten these, never loosen them.
RISK_CEILINGS = {"max_trade_risk": 0.005, "max_open_risk": 0.015, "max_daily_loss": 0.02, "max_weekly_loss": 0.04,
                 "max_drawdown_suspend": 0.08, "max_margin_utilization": 0.5, "max_positions": 3,
                 "max_positions_per_instrument": 1, "max_instrument_risk": 0.005, "max_cluster_risk": 0.01,
                 "correlation_threshold": 0.7}


def clamp_risk(risk: dict) -> dict:
    """Enforce the ceilings on any risk dict (e.g. a hand-edited database row): values above a ceiling,
    non-numeric or non-positive values fall back to the ceiling."""
    out = dict(risk)
    for k, cap in RISK_CEILINGS.items():
        try:
            v = float(out.get(k, cap))
        except (TypeError, ValueError):
            v = cap
        out[k] = cap if (v <= 0 or v > cap) else (int(v) if isinstance(cap, int) else v)
    return out


def get_settings() -> dict:
    out = json.loads(json.dumps(DEFAULT_SETTINGS))
    with session() as s:
        for row in s.scalars(select(Setting)):
            v = json.loads(row.value)
            # merge dict sections so keys added in newer versions keep their defaults
            out[row.key] = {**out[row.key], **v} if isinstance(v, dict) and isinstance(out.get(row.key), dict) else v
    out["risk"] = clamp_risk(out["risk"])
    return out


def set_setting(key: str, value) -> None:
    if key not in DEFAULT_SETTINGS:
        raise KeyError(key)
    with session() as s:
        row = s.get(Setting, key)
        if row is None:
            s.add(Setting(key=key, value=json.dumps(value)))
        else:
            row.value = json.dumps(value); row.updated_at = utcnow()
    audit("settings", "update", {key: value})


def audit(actor: str, event_: str, details=None) -> None:
    with session() as s:
        s.add(AuditLog(actor=actor, event=event_, details=json.dumps(details or {}, default=str)))


class SplitPlan(Base):
    """Fixed chronological split per instrument/timeframe. Holdout start never moves."""
    __tablename__ = "split_plans"
    key: Mapped[str] = mapped_column(String(48), primary_key=True)   # INSTR:TF
    train_end: Mapped[dt.datetime] = mapped_column(DateTime)
    valid_end: Mapped[dt.datetime] = mapped_column(DateTime)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


class SpecVersion(Base):
    """Spec versions recorded locally (manual verification through the admin UI). Append-only."""
    __tablename__ = "spec_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    version: Mapped[int] = mapped_column(Integer)
    data: Mapped[str] = mapped_column(Text)
    verified_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (UniqueConstraint("symbol", "version", name="uq_specver"),)


class Task(Base):
    """Persistent work queue. One row per unit of research work; retried with backoff; never deleted."""
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service: Mapped[str] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)       # experiment | validate | evolve | verify
    payload: Mapped[str] = mapped_column(Text, default="{}")
    dedup_key: Mapped[str] = mapped_column(String(96), index=True)
    status: Mapped[str] = mapped_column(String(12), default="queued", index=True)  # queued|running|done|failed|dead
    priority: Mapped[float] = mapped_column(Float, default=1.0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    not_before: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    worker_pid: Mapped[int] = mapped_column(Integer, default=0)
    result: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")


class MarketRegime(Base):
    """Regime observations per instrument/timeframe (append-only history)."""
    __tablename__ = "market_regimes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    instrument: Mapped[str] = mapped_column(String(32), index=True)
    timeframe: Mapped[str] = mapped_column(String(8))
    bar_ts: Mapped[dt.datetime] = mapped_column(DateTime)
    regime: Mapped[str] = mapped_column(String(32))
    adx: Mapped[float | None] = mapped_column(Float, nullable=True)
    vol_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    trend_dir: Mapped[int] = mapped_column(Integer, default=0)
    ret_20: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)
    __table_args__ = (UniqueConstraint("instrument", "timeframe", "bar_ts", name="uq_regime"),)


class SourceHealth(Base):
    """Per-host data source health (updated on every request)."""
    __tablename__ = "source_health"
    host: Mapped[str] = mapped_column(String(64), primary_key=True)
    ok_count: Mapped[int] = mapped_column(Integer, default=0)
    fail_count: Mapped[int] = mapped_column(Integer, default=0)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    last_ok: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    last_failure: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="")
    last_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
