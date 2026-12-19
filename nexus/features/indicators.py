"""Causal indicators: every value at row t uses only rows <= t (verified by truncation tests)."""
from __future__ import annotations
import numpy as np
import pandas as pd


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def rsi(s: pd.Series, n: int = 14) -> pd.Series:
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()
    rs = up / dn.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100.0).where(up.notna())


def bollinger(s: pd.Series, n: int, k: float):
    m = sma(s, n); sd = s.rolling(n, min_periods=n).std()
    return m, m + k * sd, m - k * sd


def donchian_prior(df: pd.DataFrame, n: int):
    """Channel of the PREVIOUS n bars (excludes the current bar)."""
    return df["high"].rolling(n, min_periods=n).max().shift(1), df["low"].rolling(n, min_periods=n).min().shift(1)


def adx(df: pd.DataFrame, n: int = 14) -> pd.Series:
    up = df["high"].diff(); dn = -df["low"].diff()
    pdm = np.where((up > dn) & (up > 0), up, 0.0); ndm = np.where((dn > up) & (dn > 0), dn, 0.0)
    a = atr(df, n)
    pdi = 100 * pd.Series(pdm, index=df.index).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean() / a
    ndi = 100 * pd.Series(ndm, index=df.index).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean() / a
    dx = 100 * (pdi - ndi).abs() / (pdi + ndi).replace(0, np.nan)
    return dx.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def zscore(s: pd.Series, n: int) -> pd.Series:
    return (s - sma(s, n)) / s.rolling(n, min_periods=n).std()


def realized_vol(s: pd.Series, n: int) -> pd.Series:
    return np.log(s).diff().rolling(n, min_periods=n).std()


def rolling_pct_rank(s: pd.Series, n: int) -> pd.Series:
    """Percentile of the current value within the trailing window (causal)."""
    return s.rolling(n, min_periods=max(10, n // 4)).rank(pct=True)


def regime(df: pd.DataFrame, n: int = 50) -> pd.Series:
    """Causal regime label: trend/range x high/low volatility."""
    a = adx(df, 14)
    vol = realized_vol(df["close"], 20)
    vr = rolling_pct_rank(vol, n * 10)
    trend = np.where(a > 25, "trend", "range")
    v = np.where(vr > 0.5, "highvol", "lowvol")
    lab = pd.Series([f"{t}_{x}" for t, x in zip(trend, v)], index=df.index)
    return lab.where(a.notna() & vr.notna(), "unknown")
