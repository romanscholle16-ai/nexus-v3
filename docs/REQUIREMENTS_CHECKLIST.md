# NEXUS V3 requirements checklist

Audit date: 2026-12-19, at commit `main` HEAD.

Classifications:
1. COMPLETE AND TESTED
2. IMPLEMENTED BUT NOT TESTED
3. PARTIALLY IMPLEMENTED
4. NOT IMPLEMENTED
5. BLOCKED BY EXTERNAL ACCESS OR MISSING INFORMATION

A row is class 1 only if an automated test exercises the behaviour, or the behaviour was run and checked in this environment (named in the Evidence column). A file or function existing is not evidence. Test names refer to `tests/`.

## Account, objectives, markets

| Requirement | Class | Evidence / note |
|---|---|---|
| $500 starting account, USD | 1 | `test_overview_has_no_fabricated_equity_without_history` |
| 15% / 50% monthly targets and at least 1 trade a week, shown as targets only, never used to loosen gates | 1 | Overview shows progress against the targets. No code path reads the targets in a gate (checked by code search). Dashboard smoke test covers the display. |
| Exchange BTCC: execution modelled on BTCC specifications | 5 | Verified from official text: funding schedule and formula, the 1.2% liquidation fee and crypto rollover NOT_APPLICABLE (spec v3). Not verified: fees, contract sizes, ticks, minimum quantity, leverage, margin tiers and trading hours. The fee table is rendered by JavaScript and contract details appear only in the logged-in trading interface. |
| BTC, ETH, SOL perpetuals | 1 | data, backtests and paper trading run live in this environment; `test_paper_signal_fill_stop_cycle` |
| S&P 500, Nasdaq 100 | 3 | Research uses Yahoo index data. Paper trading is blocked: no free real-time bid/ask exists, and the BTCC product type (CFD or tokenized futures) is unknown. |
| Timeframes 1m to 1d | 3 | All 9 exist for crypto. Indices lack 1m, 3m, 4h and 12h because the free source has no such history. Data Health shows these as MISSING. |
| Style to timeframe mapping (scalp / intraday / day / swing / position) | 1 | `families.STYLE_TFS`, `allowed_tfs`; experiments record their style |

## Architecture

| Requirement | Class | Evidence / note |
|---|---|---|
| FastAPI backend bound to 127.0.0.1:8765 | 1 | `test_lifecycle`; CHECK_NEXUS against the live instance |
| React + TypeScript dashboard | 1 | `npm run build`; Playwright smoke test of all 16 tabs (`frontend/tests/smoke.cjs`) |
| Database (SQLite WAL; PostgreSQL via `NEXUS_DATABASE_URL`) | 1 for SQLite, 2 for PostgreSQL | persistence tests. PostgreSQL has not been tested. |
| Custom event-driven backtester | 1 | `test_engine*`, `test_review_regressions`; independent verification, 72 checks against a separate implementation (`docs/INDEPENDENT_VERIFICATION.md`). One bug was found and fixed. |
| Runs without Claude or any AI service after deployment | 1 | No AI or Anthropic import or network call exists in `nexus/` (code search). The services are deterministic Python. |
| Windows-compatible app with .bat commands | 2 | The scripts and the CRLF line endings were written for Windows, and the Linux equivalents pass `test_lifecycle`. They have not been run on Windows (see Installation). |
| Development subagents in `.claude/agents` (Opus, Sonnet, Haiku roles) | 1 | 11 role files. This session used a Sonnet dashboard agent and an Opus verification agent. |

## Data

| Requirement | Class | Evidence / note |
|---|---|---|
| Provenance: source, retrieval time, sha256 and version for every dataset | 1 | `store.py`, Data Health; archive reproducibility 70/70 with matching hashes |
| Immutable raw files and versioned clean datasets | 1 | `save_raw` never overwrites; a new version is created only when content changes |
| Validation: gaps, duplicates, OHLC consistency, misalignment, outliers | 1 | `test_data_validation` (4) |
| Look-ahead prevention (incomplete candles, revised data, signal-bar trading, future regimes) | 1 | `test_lookahead` (6) deliberately injects leaks |
| Never fabricate data: missing data shown as missing | 1 | `test_cleaning_never_invents_bars`; UI "no data" states checked in screenshots |
| Data-quality and source-health service | 1 | `test_internet_outage_recorded_and_raised`, `test_rate_limit_then_recovery`; live `/api/data/health` |
| BTCC as a data source | 5 | No public BTCC market-data API was found. Proxies are used instead: the Binance USDT-M archive and OKX. |

## Research and discovery

| Requirement | Class | Evidence / note |
|---|---|---|
| Hypothesis-driven discovery (10 families) | 1 | runs live (70 archived experiments + new ones); `test_every_family_is_causal` |
| Research coordinator using graveyard evidence, regimes and coverage | 1 | `test_regime_multiplier_direction`; plan exercised on a sandbox copy of the live DB |
| Evolution / optimisation (train-only fitness) | 2 | Ran in production (strategies 8–11 were its children). There is no unit test of GA mechanics. |
| Market analysis / regime detection | 2 | Ran live (13 regimes stored). Only causality is tested (`test_indicators_causal`). |
| Experiment registry, nothing deleted, graveyard with reasons | 1 | Archive export/import; `test_unverified_specs_block_final_qualification`; the dashboard graveyard |
| Preserve the 70 experiments | 1 | `research_archive/cloud_session_2026-12-19` (70 experiments, 70 graveyard entries, 28 stage reports). All 70 reproduced bit-identically on engine v2 (REPRODUCIBILITY.json). After the verification fixes, 75 of 75 reproduced, including 5 new experiments (REPRODUCIBILITY_engine_v3.json). `nexus.cli init` imports them into a fresh install (run twice, idempotent). |

## Validation and anti-overfitting

| Requirement | Class | Evidence / note |
|---|---|---|
| 12 qualification stages with a report per stage | 1 | runs live; stage reports in the DB and dashboard |
| Deflated Sharpe with the full trial count (floor 100) | 1 | `test_dsr_penalises_multiple_testing`, `test_common_calendar_holdout_and_trial_floor` |
| PBO (CSCV) | 1 | `test_pbo_noise_and_edge` |
| Walk-forward with in-sample re-optimisation, embargo, purging | 3 | Implemented in stage 4, which ran live. The embargo and purge boundaries have no dedicated unit test. |
| Single untouched holdout, evaluated once | 1 | `test_common_calendar_holdout_and_trial_floor`; the code refuses re-evaluation |
| Monte Carlo and bootstrap | 1 | `test_monte_carlo_known_cases` |
| Cost stress (2× costs, including funding and financing) | 1 | `test_cost_stress_reduces_funding_receipts`, `test_stress_multiplier` |
| Independent reproduction (stage 9) and independent verification service | 1 | `reproduce.py` (now handles limit-entry maker fees and liquidation fees); verification service ran live; `docs/INDEPENDENT_VERIFICATION.md` |
| Real-time compatibility gate (stage 10) | 2 | runs inside the pipeline. There is no dedicated unit test. |
| Paper-trading stage (11) and final qualification (12), which needs verified specs | 1 for the block, 5 for passing | `test_unverified_specs_block_final_qualification`. No strategy can reach stage 12 until the BTCC specs are verified. |

## Execution modelling

| Requirement | Class | Evidence / note |
|---|---|---|
| Maker/taker fees, spread, slippage | 1 | `test_costs` (values are REFERENCE_UNCONFIRMED) |
| Funding at the actual settlement times with historical rates | 1 | `test_funding_charged_on_actual_rates`, `test_funding_at_exit_bar_open_is_charged` (rates come from proxy venues) |
| CFD overnight financing, Wednesday triple | 1 for the mechanics, 5 for the rate | `test_financing_*`. The product rate is unavailable. |
| Tokenized rollover (16:00 UTC, opening price × lots × rate × days) | 1 for the mechanics, 5 for applicability to the indices | `test_rollover_formula_and_engine`, `test_crypto_has_no_rollover` |
| Liquidation price, tiered maintenance margin, separate liquidation fee (forced liquidation when a bar opens beyond the liquidation price) | 1 | `test_liquidation_*`, `test_gap_beyond_liquidation_is_forced_liquidation_with_fee`, `test_tiered_mmr_selects_tier`. The 1.2% crypto fee is VERIFIED; the margin tiers are unverified. |
| Trailing stops, limit non-fills, partial fills, scale-out, maximum order size | 1 | `test_engine_features` (12) |
| Simulated fills labelled as simulated | 1 | `PaperOrder.simulated=True`; dashboard labels every fill SIMULATED |
| Real BTCC fills and latency | 5 | Not possible without live access. Live trading is disabled by design. |

## Risk and portfolio

| Requirement | Class | Evidence / note |
|---|---|---|
| 0.5% risk per trade including costs | 1 | `test_size_from_stop_distance`, `test_rejects_when_min_qty_exceeds_budget` |
| 1.5% combined open risk, 2% daily, 4% weekly, 8% drawdown suspension | 1 | `test_open_risk_cap`, `test_limit_breaches`, `test_daily_loss_halt` |
| Maximum positions, per-instrument limit, concentration, correlated-cluster risk | 1 | `test_portfolio_gate_rules`; wired into paper trading and the backtest replay |
| Allocation (inverse volatility) that never raises risk | 1 | `test_risk_multiplier_never_increases_risk`; the service ran live (no paper strategies yet, so the weights are empty) |
| Manual resume after suspension with typed confirmation | 1 | `test_resume_requires_typed_confirmation` (the success path has not been exercised because nothing is suspended) |
| Risk limits can only be tightened from the UI or API | 1 | `test_risk_settings_cannot_be_loosened` |
| Separate crypto and index portfolios | 1 | separate paper accounts and portfolio replays |
| Never increase risk to reach targets | 1 | sizing rejects instead of upsizing (`test_insufficient_balance_rejected_never_upsized`) |

## Paper trading

| Requirement | Class | Evidence / note |
|---|---|---|
| Live crypto paper trading on real order books (OKX) | 1 | `test_paper_signal_fill_stop_cycle` (live network); running in this environment |
| Index paper trading | 5 | no real-time bid/ask source |
| Live trading never enabled automatically | 1 | `LIVE_TRADING_ENABLED=False` constant; asserted in the paper engine; badge in the UI; no order-placement code exists |

## Services, scheduling and operations

| Requirement | Class | Evidence / note |
|---|---|---|
| 13 specialised services with recorded results (Agent Activity) | 1 | `test_new_endpoints_respond`; live `/api/agents` |
| Persistent task queue: priority, dedup, retries with backoff, dead tasks kept | 1 | `test_services` (8) |
| Resource-aware scheduling | 1 | `test_resource_aware_deferral` |
| Scheduler, supervisor watchdog, PID locks, recovery after crash or restart | 1 | `test_lifecycle` (kills the worker and the watchdog restarts it), `test_recover_abandoned_jobs_after_crash`, `test_crash_recovery_requeues` |
| START / STOP / RESTART / CHECK / BACKUP / RESTORE | 1 (Linux), 2 (Windows) | `test_lifecycle` runs the CLI that the .bat files call |
| CHECK shows backend, frontend, DB, scheduler, worker, ingestion, paper trading, last experiment, active jobs, errors | 1 | `test_lifecycle`; live output in the final report |
| Backup integrity (sha256 manifest, integrity_check); RESTORE verifies first | 1 | `test_backup_has_verified_manifest`, `test_corrupt_backup_refused_and_live_db_untouched` (4 corruption kinds) |
| Log rotation | 2 | `RotatingFileHandler` for the worker log; size rotation of `*.out.log` and supervisor.log before spawn. There is no test. |
| Failure tests: internet outage, BTCC unavailable, invalid data, DB interruption, worker crash, scheduler crash, restart, duplicate jobs, interrupted experiments, corrupt backup, insufficient balance, missing specs | 1 | `test_failures` (12 tests, 15 cases), `test_lifecycle`, `test_data_validation` |
| Long-running stability (soak) test | 1 | `scripts/soak_test.py`, 60 minutes against the live instance: 120 samples, 0 failures, 0 process restarts, API ≤ 220 ms. Worker RSS fluctuated between 330 and 401 MB with the research cycles, with no monotonic growth. A multi-day run on the target PC is still recommended. |
| Secrets audit of the Git history | 1 | No keys, tokens or private keys in any commit. No .env or DB files are tracked. `.gitignore` is hardened. The only personal data is the owner's own commit author metadata. |

## Dashboard (16 sections)

| Section | Class | Evidence |
|---|---|---|
| Overview, Crypto Markets, Index Markets, Live Market Monitor, Strategy Research Lab, Strategy Performance, Experiment History, Strategy Graveyard, Portfolio, Paper Trading, Risk Management, Data Health, System Health, Agent Activity, BTCC Specifications, Settings | 1 | Playwright smoke test: every tab renders with no console errors. The invalid spec-verification path shows the server's 400 error. Pause and resume work. |
| BTCC spec admin and manual verification workflow | 1 | `test_spec_verification_requires_official_source`, `test_spec_verification_appends_version` |

## Installation

| Requirement | Class | Evidence / note |
|---|---|---|
| Windows install and launch on the user's PC at http://127.0.0.1:8765/ | 5 | This build ran in a cloud Linux container with no connection to the user's PC (no Remote Control folder was available). INSTALL_NEXUS.bat needs no admin rights but has not been run on Windows. |
| Autostart without admin rights | 2 | per-user Startup-folder entry (Windows), crontab @reboot (Linux) |
