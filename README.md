# NEXUS V3: autonomous quantitative research lab (paper trading only)

NEXUS discovers, stress-tests and paper-trades rule-based strategies for BTC/ETH/SOL perpetuals and the
S&P 500 / Nasdaq 100. Execution is modelled on BTCC. It runs entirely on local Python processes:
**no Claude, no AI API, and no paid service is needed after installation.** Live trading is not
implemented (`LIVE_TRADING_ENABLED = False`, asserted in the paper engine).

> Objectives (15% per month primary, 50% stretch, at least 1 trade per week) are research
> **targets**. They are not expectations. No gate is ever loosened to reach them.

## Install and run (Windows)
1. Install Python 3.11+ (tick "Add to PATH").
2. Double-click **INSTALL_NEXUS.bat**. This creates `.venv`, installs requirements, and registers
   autostart at logon with Task Scheduler.
3. Double-click **START_NEXUS.bat**, then open http://127.0.0.1:8765/

| Command | What it does |
|---|---|
| START_NEXUS.bat | starts the supervisor, which keeps the API and worker alive (watchdog with backoff) |
| STOP_NEXUS.bat | graceful stop of all processes |
| RESTART_NEXUS.bat | stop, then start |
| CHECK_NEXUS.bat | health report; exit code 0 means healthy |
| BACKUP_NEXUS.bat | consistent online DB backup to `var/backups/` (also runs daily automatically) |
| RESTORE_NEXUS.bat [file\|latest] | takes a safety backup, stops, restores, restarts |

Linux/macOS: `scripts/{start,stop,restart,check,backup,restore}_nexus.sh`. The first run downloads
about 1 GB of historical data, which takes 10–20 minutes.

## What runs autonomously (`nexus/orchestrator/worker.py`)
| Every | Job |
|---|---|
| 30 min | data refresh: download, validate, build a new clean dataset version only if content changed |
| 20 s | paper trading: live quotes and order book, signals on closed bars, simulated fills, stops/TP, funding, risk limits |
| 5 min | monitor: Stage 11 evaluation, deterioration suspension |
| 60 min | research cycle: 6 new hypothesis-driven experiments, then candidates validated through stages 2–10 |
| every 3rd cycle | evolution: GA children of promising configurations (train-only fitness) |
| daily | markdown report (`var/reports/`) and backup |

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
* `orchestrator`: worker, supervisor, jobs and backup
* `api`: FastAPI

The other top-level directories:
* `frontend/`: React + TypeScript dashboard (the built `dist/` is served by the API)
* `tests/`: pytest suite
* `.claude/agents/`: development subagent roles (used only while developing)

Tests: `python -m pytest tests -q`
