"""Data quality checks. Pure functions on a DataFrame indexed by UTC open-time."""
from __future__ import annotations
import numpy as np
import pandas as pd

COLS = ["open", "high", "low", "close", "volume"]


def to_ms(idx: pd.DatetimeIndex) -> np.ndarray:
    """Epoch milliseconds independent of the index's internal resolution (ns/us/ms)."""
    return ((idx - pd.Timestamp(0)) // pd.Timedelta(milliseconds=1)).to_numpy(dtype="int64")


def validate_ohlcv(df: pd.DataFrame, tf_ms: int, session_aware: bool = False) -> dict:
    rep: dict = {"rows": int(len(df))}
    if df.empty:
        rep["status"] = "empty"; return rep
    idx = df.index
    rep["duplicates"] = int(idx.duplicated().sum())
    rep["unsorted"] = bool(not idx.is_monotonic_increasing)
    ms = to_ms(idx)
    align = min(tf_ms, 1_800_000) if session_aware else tf_ms   # US cash session opens on :30
    rep["misaligned_ts"] = int((ms % align != 0).sum()) if tf_ms < 86_400_000 else 0
    bad_ohlc = (df["high"] < df[["open", "close", "low"]].max(axis=1)) | (df["low"] > df[["open", "close", "high"]].min(axis=1))
    rep["invalid_ohlc"] = int(bad_ohlc.sum())
    rep["nonpositive_price"] = int((df[["open", "high", "low", "close"]] <= 0).any(axis=1).sum())
    rep["nan_rows"] = int(df[COLS].isna().any(axis=1).sum())
    rep["negative_volume"] = int((df["volume"] < 0).sum())
    rep["zero_volume"] = int((df["volume"] == 0).sum())
    u = idx[~idx.duplicated()].sort_values()
    d = np.diff(to_ms(u))
    gaps = d[d > tf_ms]
    if session_aware:  # ignore expected closures (overnight, weekends, holidays)
        limit = 4 * 86_400_000 if tf_ms >= 86_400_000 else 4 * 3_600_000
        gaps = gaps[gaps < limit]
    rep["gaps"] = int(len(gaps))
    rep["missing_bars"] = int(((gaps // tf_ms) - 1).sum()) if len(gaps) else 0
    rep["median_spacing_ms"] = int(np.median(d)) if len(d) else 0
    rep["wrong_resolution"] = bool(len(d) and np.median(d) > (4 * 86_400_000 if tf_ms >= 86_400_000 else 2 * tf_ms))
    r = np.log(df["close"]).diff().dropna()
    if len(r) > 50:
        mad = np.median(np.abs(r - np.median(r))) * 1.4826 or 1e-12
        rep["extreme_moves"] = int((np.abs(r) > 12 * mad).sum())
    else:
        rep["extreme_moves"] = 0
    hard = int(rep["wrong_resolution"]) * 10**6 + rep["duplicates"] + rep["invalid_ohlc"] + rep["nonpositive_price"] + rep["nan_rows"] + rep["negative_volume"] + rep["misaligned_ts"]
    rep["status"] = "pass" if hard == 0 and not rep["unsorted"] else "warn"
    return rep


def clean_ohlcv(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Remove rows that are provably invalid. Never interpolate or invent bars."""
    log = {}
    n0 = len(df)
    df = df.sort_index()
    df = df[~df.index.duplicated(keep="first")]
    log["dropped_duplicates"] = n0 - len(df)
    bad = (df[["open", "high", "low", "close"]] <= 0).any(axis=1) | df[COLS].isna().any(axis=1) | (df["volume"] < 0)
    bad |= (df["high"] < df[["open", "close", "low"]].max(axis=1)) | (df["low"] > df[["open", "close", "high"]].min(axis=1))
    log["dropped_invalid"] = int(bad.sum())
    df = df[~bad]
    return df, log
