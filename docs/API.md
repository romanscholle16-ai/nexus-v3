# NEXUS V3 REST API

Base: `http://127.0.0.1:8765`. Real sample responses: `docs/api_samples/*.json` (taken from a real run).

| Method | Path | Purpose |
|---|---|---|
| GET | /api/overview | account overview, objectives, paper performance, equity curve, strategy counts, health summary |
| GET | /api/markets/{crypto\|index} | per instrument: live quote, regime, strategies, experiments by timeframe, open paper positions, recent signals, spec + verification; index adds `session` |
| GET | /api/strategies?status=&portfolio=&instrument=&family=&q=&limit=&offset= | strategy search |
| GET | /api/strategies/{id} | strategy, all stage reports (details JSON), originating experiment, graveyard entry |
| GET | /api/experiments?limit=&offset=&status=&family=&instrument=&timeframe= | experiment registry |
| GET | /api/graveyard?stage=&limit=&offset= | rejected strategies with reasons; `by_stage` counts |
| GET | /api/lab | stage counts, hypotheses (bandit stats), recent strategies, running jobs, experiment status by style |
| GET | /api/portfolio/{crypto\|index\|combined} | portfolio backtest replay (metrics, correlation, exposure overlap, risk concentration, equity curve), market correlation, paper accounts, exposure, paper performance |
| GET | /api/market-monitor | quotes (bid/ask/spread bps/funding/vol/regime/source/age), active signals, index session |
| GET | /api/paper | paper accounts, positions, simulated orders |
| GET | /api/health | processes, jobs, failures, queue, resources, last cycles |
| GET | /api/specs | BTCC spec document + per-instrument verification |
| GET | /api/data/datasets | latest clean dataset per instrument/tf with provenance + quality report |
| GET | /api/settings | all settings |
| PUT | /api/settings/{key} | body = JSON value for that key (account, objectives, risk, markets, timeframes, research, qualification, data_sources, paper, system) |
| POST | /api/control/pause, /api/control/resume | master pause/resume |
| GET | /api/audit?limit= | audit log |

Values may be `null` when no data exists yet: the UI must show an explicit "no data yet" state, never placeholder numbers.

## Services, risk and administration (added in the finish/verify pass)

All endpoints bind to 127.0.0.1 only. Nothing here can place a real order: `LIVE_TRADING_ENABLED` is a code constant (False).

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/system` | Health snapshot: processes (supervisor/api/worker pid + alive), scheduler heartbeat, last successful run of each job, last experiment, active jobs/tasks, task-queue counts, recent errors, failed jobs, CPU/memory/disk |
| GET | `/api/agents` | The 13 services (role, last recorded activity, task counts), the latest tasks (status, attempts, errors) and the activity feed |
| GET | `/api/data/health` | Dataset status per instrument x timeframe (OK / STALE / MISSING / REJECTED / WARN) and per-host source health (UP / DEGRADED / DOWN) |
| GET | `/api/regimes` | Current regime label per instrument x timeframe (trend/range x high/low volatility) |
| GET | `/api/research/plan?limit=20` | Research coordinator's ranked plan (score, evidence, regime, coverage) |
| GET | `/api/risk` | Limits, mandated ceilings, and per-portfolio usage: drawdown, daily/weekly loss, open risk, margin, positions, suspension, breaches |
| POST | `/api/paper/{portfolio}/resume` | Manual review after a drawdown suspension. Body `{"confirm": "RESUME <portfolio>", "note": "<at least 10 characters>"}`. Re-bases the high-water mark (old value kept in the audit log). Limits are unchanged. |
| GET | `/api/specs/admin` | Every critical BTCC field with value, status, source and version, plus the last spec-monitor check |
| POST | `/api/specs/{symbol}/verify` | Manual verification. Body `{"updates": {field: {"value": v, "source_url": "https://www.btcc.com/...", "quote": "exact text", "status": "VERIFIED"\|"NOT_APPLICABLE"}}, "verified_by": "name"}`. Appends a new immutable spec version; rejected without an official btcc.com https URL and a quote |
| PUT | `/api/settings/risk` | Partial update. Values above the mandated ceilings (0.5% per trade, 1.5% open, 2% daily, 4% weekly, 8% drawdown, ...) return 400: risk can only be tightened |
