"""Specialised NEXUS services. Each is deterministic Python (no AI service required), records its
work in the task queue and the audit log (actor = service name), and is shown in Agent Activity."""
SERVICES = {
    "research_coordinator": "Plans research: ranks family x market x timeframe using graveyard findings, regime fit and coverage; enqueues experiments.",
    "market_analysis": "Classifies each market's current regime (trend/range x vol) and stores the history.",
    "discovery": "Runs hypothesis-driven experiments on training data (bandit over hypotheses).",
    "development": "Advances candidates through the 12 qualification stages.",
    "optimization": "Evolves promising parameter sets (train-only fitness, neighbours checked for stability).",
    "anti_overfitting": "DSR, PBO, walk-forward, purged CV, Monte Carlo, bootstrap (inside the stage pipeline).",
    "data_quality": "Checks dataset freshness, validation status, gaps and data-source health.",
    "btcc_execution": "Maintains the BTCC spec registry, verification status, staleness and source reachability.",
    "regime_detection": "Regime-conditional performance (stage 8) and current regime labels.",
    "portfolio_construction": "Inverse-volatility allocation weights (never raises risk above the per-trade cap).",
    "risk": "Pre-trade portfolio gate and daily/weekly/drawdown suspension.",
    "independent_verification": "Re-runs qualified/paper strategies from raw data with an independent cost model.",
    "health": "Process, heartbeat, resource and error monitoring.",
}
