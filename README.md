# NEXUS V3: autonomous quantitative research lab (paper trading only)

NEXUS discovers, stress-tests and paper-trades rule-based strategies for BTC/ETH/SOL perpetuals and the
S&P 500 / Nasdaq 100. Execution is modelled on BTCC. It runs entirely on local Python processes:
**no Claude, no AI API, and no paid service is needed after installation.** Live trading is not
implemented (`LIVE_TRADING_ENABLED = False`, asserted in the paper engine).

> Objectives (15% per month primary, 50% stretch, at least 1 trade per week) are research
> **targets**. They are not expectations. No gate is ever loosened to reach them.

## Install and run (Windows) — no administrator rights needed
1. Install Python 3.11+ from python.org (tick "Add python.exe to PATH"), or run `winget install Python.Python.3.12`.
2. Download the repository: `git clone https://github.com/romanscholle16-ai/nexus-v3.git`, or use GitHub's
   "Download ZIP" and extract it to a folder of your choice (e.g. `C:\NEXUS`).
3. Double-click **INSTALL_NEXUS.bat**. It finds Python (`py -3` or `python`), creates `.venv`, installs the
   requirements, runs `nexus.cli init` (creates the database and imports the research archive with the
   preserved experiments), runs the test suite, optionally adds a per-user Startup entry, starts NEXUS and
   opens http://127.0.0.1:8765/

| Command | What it does |
|---|---|
| START_NEXUS.bat | starts the supervisor, which keeps the API and worker alive (watchdog with backoff) |
| STOP_NEXUS.bat | graceful stop of all processes |
| RESTART_NEXUS.bat | stop, then start |
| CHECK_NEXUS.bat | backend, frontend, database, scheduler, worker, ingestion, paper trading, last experiment, active jobs, latest errors; exit code 0 means healthy |
| BACKUP_NEXUS.bat | consistent online DB backup with a sha256 manifest and `PRAGMA integrity_check` (also runs daily) |
| RESTORE_NEXUS.bat [file\|latest] | verifies the backup (zip CRC, manifest hashes, integrity check, required tables) before anything is touched, takes a safety backup, stops, restores, restarts |

`python -m nexus.cli verify-backup [file|latest]` checks a backup without restoring it.
`python scripts/soak_test.py --minutes 60` runs a stability test against a running instance.

Linux/macOS: `scripts/{start,stop,restart,check,backup,restore}_nexus.sh`. The first run downloads
about 1 GB of historical data, which takes 10–20 minutes.

## What runs autonomously (`nexus/orchestrator/worker.py`, services in `nexus/services/`)
| Every | Job |
|---|---|
| 30 min | data refresh: download, validate, build a new clean dataset version only if content changed |
| 20 s | paper trading: live quotes and order book, signals on closed bars, simulated fills, stops/TP, funding, portfolio risk gate, limits |
| 5 min | monitor: Stage 11 evaluation, deterioration suspension |
| 30 min | services: market regimes, data-quality and source-health check, inverse-volatility allocation weights |
| 60 min | research cycle: the coordinator ranks family x market x timeframe (graveyard evidence, regime fit, coverage) and enqueues experiments and validations into the persistent task queue; the queue runs them in priority order with retries and backoff, and defers when CPU, memory or disk are short |
| every 3rd cycle | evolution: GA children of promising configurations (train-only fitness) |
| daily | report, backup, BTCC spec monitor, independent verification of paper/qualified strategies |

Thirteen services (research coordination, market analysis, discovery, development, optimization,
anti-overfitting, data quality, BTCC execution modelling, regime detection, portfolio construction, risk,
independent verification, health) are deterministic Python. Their work is shown in the dashboard's
Agent Activity section.

State lives in SQLite (`var/nexus.db`, WAL). After a crash or reboot, abandoned jobs are recovered
and candidates resume at their last completed stage. Duplicate workers are prevented by PID locks
and the job ledger. The master pause/resume control is in the dashboard header.

## Qualification pipeline (each stage writes a report; a failure sends the strategy to the graveyard)
1. Train screen (profit, PF, trades)
2. Sample size
3. Parameter-neighbour stability and PBO (CSCV)
4. Walk-forward with in-sample re-optimisation, embargo, and Deflated Sharpe using the full
   experiment registry as the trial count
5. Untouched holdout (evaluated once per strategy)
6. Costs at 2×
7. Regimes
8. Trade bootstrap Monte Carlo and block-bootstrap Sharpe
9. Independent reproduction (dataset hash, determinism, independent P&L and fee recomputation,
   ledger reconciliation)
10. Real-time compatibility gate
11. Paper trading consistency
12. Final qualification, which **requires verified BTCC specs**

## Important limitations
See `docs/DEVLOG.md` → Blockers. In short:
* BTCC specs are unverified (the site blocks automated access), so nothing can reach Stage 12
  until you verify them (`docs/SPEC_VERIFICATION.md`).
* Crypto data comes from proxy venues: Binance USDT-M archive for history, OKX for live data.
* Index strategies cannot paper trade, because no free real-time bid/ask exists for them.
* Fills are simulated (order-book walk for crypto, bar-based in backtests). They are approximations and are
  never presented as actual fills.

## Risk controls (can be tightened in Settings, never loosened: the API rejects higher values)
0.5% risk per trade incl. costs, 1.5% combined open risk, 2% daily loss, 4% weekly loss, 8% drawdown
suspension (manual review with typed confirmation to resume), at most 3 positions and 1 per instrument,
1% per-instrument and per-correlated-cluster risk, separate crypto and index accounts.

## Layout
`nexus/` contains these packages:
* `core`: configuration and database
* `specs`: BTCC spec database
* `data`: sources, ingestion and validation
* `features`: indicators
* `strategies`: families
* `backtest`: engine, costs and metrics
* `validation`: the pipeline
* `discovery`: explorer and evolution
* `risk`, `portfolio` and `paper`
* `orchestrator`: worker, supervisor, jobs, backup, research archive
* `services`: task queue and the thirteen research/ops services
* `api`: FastAPI

The other top-level directories:
* `frontend/`: React + TypeScript dashboard (the built `dist/` is served by the API)
* `tests/`: pytest suite
* `research_archive/`: committed JSONL export of the research history (experiments, graveyard, stage reports) plus a reproducibility report
* `.claude/agents/`: development subagent roles (used only while developing)

Tests: `python -m pytest tests -q`
