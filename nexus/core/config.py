"""Central configuration. Values persist in the `settings` table; these are defaults."""
from __future__ import annotations
import os
from pathlib import Path

CODE_ROOT = Path(__file__).resolve().parents[2]          # where the nexus package lives
ROOT = Path(os.environ.get("NEXUS_HOME", CODE_ROOT))      # data/state home
VAR = ROOT / "var"
RAW_DIR = VAR / "data" / "raw"          # immutable downloaded files
CLEAN_DIR = VAR / "data" / "clean"      # versioned cleaned datasets
REPORT_DIR = VAR / "reports"
BACKUP_DIR = VAR / "backups"
LOG_DIR = VAR / "logs"
for _d in (RAW_DIR, CLEAN_DIR, REPORT_DIR, BACKUP_DIR, LOG_DIR):
    _d.mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.environ.get("NEXUS_DATABASE_URL", f"sqlite:///{(VAR / 'nexus.db').as_posix()}")
API_HOST = os.environ.get("NEXUS_HOST", "127.0.0.1")
API_PORT = int(os.environ.get("NEXUS_PORT", "8765"))

# Live trading is not implemented. This flag exists only so code can assert on it.
LIVE_TRADING_ENABLED = False

DEFAULT_SETTINGS: dict = {
    "account": {"starting_balance": 500.0, "currency": "USD",
                 "allocation": {"crypto": 0.6, "index": 0.4}},
    "objectives": {"monthly_primary": 0.15, "monthly_stretch": 0.50, "min_trades_per_week": 1.0},
    "risk": {"max_trade_risk": 0.005, "max_open_risk": 0.015, "max_daily_loss": 0.02,
              "max_weekly_loss": 0.04, "max_drawdown_suspend": 0.08, "max_margin_utilization": 0.5,
              "max_positions": 3, "max_positions_per_instrument": 1, "max_instrument_risk": 0.005,
              "correlation_threshold": 0.7, "max_cluster_risk": 0.01},
    "markets": {"crypto": ["BTCUSDT", "ETHUSDT", "SOLUSDT"], "index": ["US500", "NAS100"]},
    "timeframes": ["1m", "3m", "5m", "15m", "30m", "1h", "4h", "12h", "1d"],
    "research": {"cycle_minutes": 60, "experiments_per_cycle": 6, "evolution_every_n_cycles": 3,
                  "data_refresh_minutes": 30},
    "qualification": {"min_trades": 30, "min_profit_factor": 1.15, "max_pbo": 0.5,
                       "min_dsr": 0.95, "min_dsr_trials": 100, "min_wf_positive_frac": 0.6, "cost_stress_mult": 2.0,
                       "max_mc_ruin_prob": 0.05, "min_regimes_positive": 2, "min_holdout_trades": 5,
                       "holdout_days": {"crypto": 90, "index": 30},
                       "paper_min_days": 14, "paper_min_trades": 10},
    "data_sources": {"crypto_history": "binance_vision_um", "crypto_live": "okx",
                      "index_history": "yahoo"},
    "paper": {"enabled": True, "poll_seconds": 20, "latency_ms": 250},
    "system": {"paused": False},
}
