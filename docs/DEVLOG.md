# NEXUS V3 development log & status (maintained by the coordinator)

## 2026-12-19: session 1 (cloud build)

### Environment findings
* Empty workspace, Python 3.13, Node 22, 4 CPU / 15 GB RAM. PostgreSQL and Redis binaries exist.
  **Decision:** use SQLite (WAL) by default. It works on Windows with no services to install.
  PostgreSQL is supported through `NEXUS_DATABASE_URL`. We replaced Redis/Celery with a persistent
  job ledger in the database plus a supervisor/watchdog, because Celery is not supported on Windows.
* Network: BTCC (403 to automated clients), Binance REST (451) and Bybit (403) are all blocked.
  These are reachable: **data.binance.vision** (USDT-M perpetual bulk archive: klines for every
  timeframe and real funding history), **OKX public REST** (live bid/ask, 20-level book,
  candles, funding) and **Yahoo chart API** (^GSPC/^NDX).
* Models: subagents use opus/sonnet. `.claude/agents/*.md` define 11 roles with model, ownership,
  deliverables, tests and reporting. The files take effect in the next Claude Code session. In
  this session, the roles were run through the generic agent type with a per-role model override
  and the role file as the brief. Substitution: none needed beyond that; Haiku roles (docs,
  maintenance) were done by the coordinator to save context.

### Completed (tested)
| Area | Evidence |
|---|---|
| Data ingestion, immutable raw files (sha256, read-only), versioned clean parquet, provenance table, quality reports | real data for 3 crypto × 9 timeframes + funding; 2 indices × 5 timeframes; tests/test_data_validation.py |
| Versioned BTCC spec DB with per-field status/source | nexus/specs/btcc_specs.json; tests/test_api.py::test_specs_report_unverified |
| Cost model (fees, spread, slippage, funding, financing incl. Wed triple, liquidation) | tests/test_costs.py (values calculated by hand) |
| Event-driven engine (next-open fills, gaps, stop-first, maker TP, funding/financing, min-qty rejects, risk sizing) | tests/test_engine.py |
| Look-ahead prevention (truncation invariance for all families/indicators; leaky code detected) | tests/test_lookahead.py |
| 10 hypothesis-driven strategy families | nexus/strategies/families.py |
| Discovery (bandit over hypotheses, dedup by fingerprint, registry) + evolution (GA, train-only fitness) | real runs on BTCUSDT |
| 12-stage pipeline with reports and graveyard; DSR, PBO (CSCV), walk-forward with embargo, Monte Carlo, bootstrap, reproduction, compatibility gate | tests/test_stats.py; real runs reject strategies with specific reasons |
| Risk sizing and account limits; portfolio replay with account-wide limits, correlation, overlap, concentration | tests/test_risk.py, tests/test_portfolio.py |
| Paper engine on real OKX quotes and order book (book-walk fills, partial/unfilled, rejections, funding, stops, TP, drawdown suspension) | live tick tested |
| Orchestrator: job ledger, dedup, crash recovery, PID locks, supervisor watchdog, CLI and .bat/.sh commands | tests/test_persistence.py, tests/test_scripts.py (real start/kill/restore/restart/stop) |
| FastAPI (17 endpoints) | tests/test_api.py |

### Blockers / limitations (honest)
1. **BTCC specs unverified** (403). No strategy can reach Stage 12. See docs/SPEC_VERIFICATION.md.
2. **Crypto history and live data come from proxy venues** (Binance archive and OKX), not BTCC.
   Prices and funding differ slightly between venues.
3. **Index products:** no real-time bid/ask source is available. The Stage 10 hard check fails
   for every index strategy, so none can paper trade, by design. Index intraday history is short
   (Yahoo gives 60 days for 5m/15m/30m and 730 days for 1h). Index 1m/3m are unavailable, and
   4h/12h are not meaningful for a 6.5-hour session.
4. Built in an ephemeral cloud container. The user must copy the repository to their Windows PC
   and run INSTALL_NEXUS.bat. The Windows `.bat` and `schtasks` autostart were written but not
   executed on Windows here. The Linux equivalents were executed and tested.
5. Historical bid/ask and order-book data are not used for backtests, because nothing free and
   honest is available. Backtests use modelled spread and slippage, and paper trading uses the
   real book.
