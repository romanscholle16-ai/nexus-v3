"""Statistical tests used by the qualification pipeline (known-answer tested)."""
from __future__ import annotations
import itertools, math
import numpy as np
import pandas as pd
from scipy import stats

EULER = 0.5772156649015329


def sharpe(r: np.ndarray) -> float:
    r = np.asarray(r, float); sd = r.std(ddof=1) if len(r) > 1 else 0.0
    return float(r.mean() / sd) if sd > 0 else 0.0


def expected_max_sharpe(n_trials: int, var_sr: float) -> float:
    """E[max SR] of n_trials independent zero-skill strategies (Bailey & Lopez de Prado 2014)."""
    if n_trials <= 1:
        return 0.0
    z1 = stats.norm.ppf(1 - 1.0 / n_trials); z2 = stats.norm.ppf(1 - 1.0 / (n_trials * math.e))
    return math.sqrt(var_sr) * ((1 - EULER) * z1 + EULER * z2)


def deflated_sharpe(r: np.ndarray, n_trials: int, var_sr: float | None = None) -> dict:
    """Probability that the true (per-period) Sharpe exceeds the multiple-testing benchmark SR0."""
    r = np.asarray(r, float); T = len(r)
    if T < 10:
        return {"dsr": 0.0, "sr": 0.0, "sr0": 0.0, "T": T, "n_trials": n_trials}
    sr = sharpe(r)
    var_sr = var_sr if (var_sr is not None and var_sr > 0) else 1.0 / T
    sr0 = expected_max_sharpe(n_trials, var_sr)
    sk = float(stats.skew(r)); ku = float(stats.kurtosis(r, fisher=False))
    den = math.sqrt(max(1 - sk * sr + (ku - 1) / 4 * sr ** 2, 1e-12))
    z = (sr - sr0) * math.sqrt(T - 1) / den
    return {"dsr": float(stats.norm.cdf(z)), "sr": sr, "sr0": sr0, "T": T, "n_trials": n_trials,
            "skew": sk, "kurtosis": ku}


def pbo_cscv(M: np.ndarray, S: int = 8) -> dict:
    """Probability of Backtest Overfitting via Combinatorially Symmetric Cross-Validation.
    M: T x N matrix of per-period returns, one column per configuration tried."""
    M = np.asarray(M, float); T, N = M.shape
    if N < 2 or T < S * 4:
        return {"pbo": 1.0, "n_splits": 0, "note": "insufficient data/configs"}
    blocks = np.array_split(np.arange(T), S)
    lams = []
    for comb in itertools.combinations(range(S), S // 2):
        is_idx = np.concatenate([blocks[i] for i in comb])
        oos_idx = np.concatenate([blocks[i] for i in range(S) if i not in comb])
        sr_is = np.array([sharpe(M[is_idx, j]) for j in range(N)])
        sr_oos = np.array([sharpe(M[oos_idx, j]) for j in range(N)])
        best = int(np.argmax(sr_is))
        rank = stats.rankdata(sr_oos)[best]          # 1..N
        w = rank / (N + 1)
        lams.append(math.log(w / (1 - w)))
    lams = np.array(lams)
    return {"pbo": float((lams <= 0).mean()), "n_splits": len(lams), "median_logit": float(np.median(lams))}


def monte_carlo_trades(r_mult: np.ndarray, risk_frac: float, n_trades: int, n_paths: int = 2000,
                       dd_threshold: float = 0.08, seed: int = 7) -> dict:
    """Bootstrap the realised R-multiple distribution into many alternative trade sequences."""
    r_mult = np.asarray(r_mult, float)
    if len(r_mult) < 5 or n_trades < 1:
        return {"note": "insufficient trades", "p_loss": 1.0, "p_dd_breach": 1.0}
    rng = np.random.default_rng(seed)
    draws = rng.choice(r_mult, size=(n_paths, n_trades), replace=True)
    eq = np.cumprod(1 + risk_frac * draws, axis=1)
    eq = np.concatenate([np.ones((n_paths, 1)), eq], axis=1)
    dd = 1 - eq / np.maximum.accumulate(eq, axis=1)
    mdd = dd.max(axis=1); fin = eq[:, -1] - 1
    return {"p_loss": float((fin <= 0).mean()), "p_dd_breach": float((mdd > dd_threshold).mean()),
            "p_survival_50dd": float((mdd < 0.5).mean()), "ret_p05": float(np.percentile(fin, 5)),
            "ret_p50": float(np.percentile(fin, 50)), "mdd_p95": float(np.percentile(mdd, 95)),
            "n_paths": n_paths, "n_trades": n_trades}


def block_bootstrap_sharpe(r: np.ndarray, block: int = 10, n: int = 1000, seed: int = 11) -> dict:
    r = np.asarray(r, float); T = len(r)
    if T < block * 3:
        return {"lo95": 0.0, "hi95": 0.0, "note": "insufficient data"}
    rng = np.random.default_rng(seed); out = []
    nb = int(np.ceil(T / block))
    for _ in range(n):
        starts = rng.integers(0, T - block + 1, size=nb)
        sample = np.concatenate([r[s:s + block] for s in starts])[:T]
        out.append(sharpe(sample))
    return {"lo95": float(np.percentile(out, 2.5)), "hi95": float(np.percentile(out, 97.5)), "median": float(np.median(out))}


def daily_returns(eq: pd.Series) -> pd.Series:
    return eq.resample("1D").last().dropna().pct_change().dropna()
