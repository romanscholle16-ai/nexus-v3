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
