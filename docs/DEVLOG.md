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

### Independent adversarial review (Opus anti-overfitting/execution reviewer): findings and resolution
| # | Confirmed defect | Resolution | Regression test |
|---|---|---|---|
| 1 | DSR trial count only counted the same instrument/tf at that moment (1–6 trials) | trials = all experiments in the portfolio search space, floored at `min_dsr_trials`=100; trial-variance floor 1/T; zero-trade experiments excluded | test_review_regressions::test_common_calendar_holdout_and_trial_floor |
| 2 | Walk-forward OOS folds were mostly train (selection) data | OOS folds now lie only inside the validation window, with a trailing in-sample re-optimisation and an embargo | real pipeline runs |
| 3 | Per-timeframe 60/20/20 splits: one timeframe trained on another's holdout | ONE calendar holdout start per portfolio (crypto: 90 days, index: 30 days), fixed at first use; stage 5 is deferred (not failed, holdout not consumed) until ≥5 holdout trades exist | same |
| 4 | Index 1d from Yahoo `range=max` was quarterly bars, yet passed validation | 10y range; resolution check (`wrong_resolution`); per-snapshot validation flags bad raw files as rejected (kept, never deleted); forming daily bar dropped | dataset rebuilt: US500/NAS100 1d = 2514 daily bars |
| 5 | Paper positions of suspended strategies were left unmanaged | flattened at market (book walk) on the next tick | — |
| 6 | Paper funding charged at most once per tick, using the current rate; backtest skipped funding for exits exactly at settlement; backtest accepted liquidation-inside-stop trades that paper rejects | all missed settlements charged using OKX settled-rate history; settlement-at-open owed by the position held into the open; engine rejects liquidation-inside-stop; cost stress also stresses funding | test_review_regressions (3 tests) |

Plausible concerns also addressed: regime gate excludes "unknown" and has tighter concentration (≤1.25); holdout PF ≥ 1.1 and prior holdout uses are recorded; the Stage 11 benchmark is now the 1×-cost expectancy and needs mean R > 0 with ≥10 trades; no entry on a signal already on at window start.

**Residual (documented, not fixed):**
* The holdout is shared by all strategies in a portfolio. Uses are counted and reported, but stage 5 applies no multiplicity correction.
* PBO measures the selection procedure over a sampled config set, not the exact search path.
* Stage 9 ledger reconciliation shares accumulators with the engine. Fees and gross P&L are recomputed independently; funding and stop fills are not.
* The geometric monthly average treats partial months as whole months.
* With $300 crypto capital at 0.5% risk, many BTC entries are rejected for minimum order size. This biases trades toward low-volatility periods. Stage 10 rejects strategies with more than 25% of entries rejected.

Research tables created before the fixes (3 strategies) were archived to `var/backups/pre_review_research_archive_*.zip` and reset. None had passed stage 4.

### Session 1 close-out state (2026-12-19 ~05:35 UTC)
* NEXUS running under the supervisor (API + worker); `check` reports HEALTHY; 73/73 tests pass; dashboard smoke test passes on every tab.
* First research results on real data: 70 experiments (66 explore, 4 evolve), 11 candidates; graveyard by stage: 59 at stage 1, 7 at stage 2, 2 at stage 3, 2 at stage 4 (DSR at 100+ trials). **No strategy has passed stage 4, so none is paper trading yet.** This is the expected honest outcome of strict gates.
* Live paper path verified against OKX via tests/test_paper_live.py: signal, book-walk fill, idempotent re-tick, stop exit. It found and fixed a bid/ask snapshot inconsistency.
* Outstanding:
  * (a) verify BTCC specs (manual)
  * (b) install on the user's Windows PC
  * (c) a real-time index bid/ask source
  * (d) residual statistical items listed above
  * (e) the UI shows PF=1e9 when there are no losing trades (JSON infinity sentinel)
