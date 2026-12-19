"""Strategy families. Each family = falsifiable hypothesis + bounded parameter grid + causal signal fn.

Signal fn contract: f(df, params) -> DataFrame[signal, stop_dist, tp_dist] where row t uses only
rows <= t. `signal` is the DESIRED position after bar t closes (+1/0/-1). The engine fills at t+1.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Callable
import numpy as np
import pandas as pd
from ..features import indicators as I

STYLE_TFS = {"scalping": ["1m", "3m", "5m"], "intraday": ["5m", "15m", "30m"], "day": ["15m", "30m", "1h"],
             "swing": ["1h", "4h", "12h"], "position": ["4h", "12h", "1d"]}


def style_for(tf: str, preferred: list[str]) -> str:
    for s in preferred:
        if tf in STYLE_TFS[s]:
            return s
    return next(s for s, tfs in STYLE_TFS.items() if tf in tfs)


def state_machine(long_entry, long_exit, short_entry, short_exit) -> np.ndarray:
    """Convert entry/exit events into a held position, causally (bar by bar)."""
    n = len(long_entry); out = np.zeros(n, dtype=int); pos = 0
    le, lx, se, sx = (np.asarray(x, dtype=bool) for x in (long_entry, long_exit, short_entry, short_exit))
    for i in range(n):
        if pos == 1 and lx[i]:
            pos = 0
        elif pos == -1 and sx[i]:
            pos = 0
        if pos == 0:
            if le[i]:
                pos = 1
            elif se[i]:
                pos = -1
        out[i] = pos
    return out


def _frame(df, signal, stop, tp=None, trail=None, limit_off=None, tp_frac=None):
    sig = pd.DataFrame({"signal": signal, "stop_dist": stop}, index=df.index)
    sig["tp_dist"] = tp if tp is not None else np.nan
    if trail is not None:
        sig["trail_dist"] = trail
    if limit_off:
        sig["entry_limit_off"] = float(limit_off); sig["limit_ttl"] = 2.0
    if tp_frac:
        sig["tp_frac"] = float(tp_frac)
    warm = sig["stop_dist"].isna()
    sig.loc[warm, "signal"] = 0
    return sig


def _dirmask(p, n):
    d = p.get("direction", "both")
    return (np.ones(n, bool) if d in ("both", "long") else np.zeros(n, bool),
            np.ones(n, bool) if d in ("both", "short") else np.zeros(n, bool))


# ---------------------------------------------------------------- families
def ema_trend(df, p):
    f, s = I.ema(df.close, p["fast"]), I.ema(df.close, p["slow"])
    a = I.atr(df, 14)
    lm, sm = _dirmask(p, len(df))
    up, dn = (f > s).to_numpy(), (f < s).to_numpy()
    sig = state_machine(up & lm, ~up, dn & sm, ~dn)
    tr = p.get("trail_atr", 0)
    return _frame(df, sig, a * p["atr_stop"], trail=(a * tr) if tr else None)


def donchian_breakout(df, p):
    hi, lo = I.donchian_prior(df, p["entry_n"])
    xhi, xlo = I.donchian_prior(df, p["exit_n"])
    a = I.atr(df, 14); c = df.close
    lm, sm = _dirmask(p, len(df))
    sig = state_machine(((c > hi).to_numpy()) & lm, (c < xlo).to_numpy(), ((c < lo).to_numpy()) & sm, (c > xhi).to_numpy())
    return _frame(df, sig, a * p["atr_stop"])


def bollinger_reversion(df, p):
    m, up, lo = I.bollinger(df.close, p["n"], p["k"])
    ad = I.adx(df, 14); a = I.atr(df, 14); c = df.close
    calm = (ad < p["adx_max"]).to_numpy()
    lm, sm = _dirmask(p, len(df))
    sig = state_machine(((c < lo).to_numpy()) & calm & lm, (c >= m).to_numpy(),
                        ((c > up).to_numpy()) & calm & sm, (c <= m).to_numpy())
    return _frame(df, sig, a * p["atr_stop"], limit_off=p.get("limit_off", 0))


def rsi_pullback(df, p):
    r = I.rsi(df.close, p["rsi_n"]); t = I.sma(df.close, p["trend_n"]); a = I.atr(df, 14); c = df.close
    lm, sm = _dirmask(p, len(df))
    up = (c > t).to_numpy(); dn = (c < t).to_numpy()
    sig = state_machine(((r < p["lo"]).to_numpy()) & up & lm, ((r > 50).to_numpy()) | ~up,
                        ((r > 100 - p["lo"]).to_numpy()) & dn & sm, ((r < 50).to_numpy()) | ~dn)
    return _frame(df, sig, a * p["atr_stop"])


def squeeze_breakout(df, p):
    m, up, lo = I.bollinger(df.close, p["n"], 2.0)
    width = (up - lo) / m
    rank = I.rolling_pct_rank(width, p["lookback"]).shift(1)   # squeeze measured BEFORE the breakout bar
    a = I.atr(df, 14); c = df.close
    sq = (rank < p["squeeze_pct"]).to_numpy()
    lm, sm = _dirmask(p, len(df))
    sig = state_machine(((c > up).to_numpy()) & sq & lm, (c < m).to_numpy(), ((c < lo).to_numpy()) & sq & sm, (c > m).to_numpy())
    return _frame(df, sig, a * p["atr_stop"], a * p["tp_atr"], tp_frac=p.get("tp_frac", 0))


def ts_momentum(df, p):
    ret = df.close.pct_change(p["lookback"])
    vol = I.realized_vol(df.close, p["lookback"])
    a = I.atr(df, 14)
    lm, sm = _dirmask(p, len(df))
    thr = vol * np.sqrt(p["lookback"]) * p["z"]
    up = (ret > thr).to_numpy(); dn = (ret < -thr).to_numpy()
    sig = state_machine(up & lm, (ret < 0).to_numpy(), dn & sm, (ret > 0).to_numpy())
    return _frame(df, sig, a * p["atr_stop"])


def opening_range(df, p):
    """Session opening-range breakout. Session = UTC day (crypto) or NY cash session (index)."""
    tz = p.get("session_tz", "UTC")
    loc = df.index.tz_localize("UTC").tz_convert(tz)
    day = pd.Series(loc.date, index=df.index)
    delta = pd.Series(df.index).diff().dropna().min() if len(df) > 1 else pd.Timedelta(0)  # true bar size, not a session gap
    nxt = loc + delta     # bar end is known from the clock alone (no future rows needed)
    if tz == "UTC":
        last_bar = np.asarray(nxt.date != loc.date)
    else:
        last_bar = np.asarray((nxt.hour * 60 + nxt.minute >= 16 * 60) | (nxt.date != loc.date))
    k = p["or_bars"]
    bar_no = df.groupby(day.values).cumcount()
    in_or = bar_no < k
    hi = df.high.where(in_or).groupby(day.values).cummax()
    lo = df.low.where(in_or).groupby(day.values).cummin()
    hi = hi.groupby(day.values).ffill(); lo = lo.groupby(day.values).ffill()
    a = I.atr(df, 14); c = df.close
    active = (bar_no >= k).to_numpy() & (bar_no < k + p["window_bars"]).to_numpy()
    lm, sm = _dirmask(p, len(df))
    rng = (hi - lo)
    sig = state_machine(((c > hi).to_numpy()) & active & lm, last_bar | (bar_no >= p["max_hold"] + k).to_numpy(),
                        ((c < lo).to_numpy()) & active & sm, last_bar | (bar_no >= p["max_hold"] + k).to_numpy())
    stop = np.maximum(rng * p["stop_frac"], a * 0.5)
    return _frame(df, sig, stop)


def zscore_reversion(df, p):
    z = I.zscore(df.close, p["n"]); a = I.atr(df, 14)
    lm, sm = _dirmask(p, len(df))
    sig = state_machine(((z < -p["z_in"]).to_numpy()) & lm, (z > -p["z_out"]).to_numpy(),
                        ((z > p["z_in"]).to_numpy()) & sm, (z < p["z_out"]).to_numpy())
    return _frame(df, sig, a * p["atr_stop"])


def mtf_pullback(df, p):
    """Higher-timeframe trend approximated causally by a slow EMA (span = mult x fast);
    entry on a lower-timeframe pullback to the fast EMA."""
    fast = I.ema(df.close, p["fast"]); slow = I.ema(df.close, p["fast"] * p["htf_mult"])
    a = I.atr(df, 14); c = df.close
    up = (fast > slow).to_numpy(); dn = (fast < slow).to_numpy()
    touch_l = (df.low <= fast).to_numpy() & (c > fast).to_numpy()
    touch_s = (df.high >= fast).to_numpy() & (c < fast).to_numpy()
    lm, sm = _dirmask(p, len(df))
    sig = state_machine(up & touch_l & lm, ~up, dn & touch_s & sm, ~dn)
    return _frame(df, sig, a * p["atr_stop"], a * p["tp_atr"])


def volume_breakout(df, p):
    hi, lo = I.donchian_prior(df, p["n"])
    vavg = I.sma(df.volume, p["n"]).shift(1)
    a = I.atr(df, 14); c = df.close
    vol_ok = (df.volume > vavg * p["vol_mult"]).to_numpy()
    lm, sm = _dirmask(p, len(df))
    sig = state_machine(((c > hi).to_numpy()) & vol_ok & lm, (c < I.ema(c, p["n"])).to_numpy(),
                        ((c < lo).to_numpy()) & vol_ok & sm, (c > I.ema(c, p["n"])).to_numpy())
    return _frame(df, sig, a * p["atr_stop"], a * p["tp_atr"])


@dataclass(frozen=True)
class Family:
    name: str
    hypothesis: str
    fn: Callable
    grid: dict
    styles: tuple
    markets: tuple = ("crypto", "index")


FAMILIES: dict[str, Family] = {f.name: f for f in [
    Family("ema_trend", "Persistent trends: when fast EMA > slow EMA, forward returns are positive net of costs.",
           ema_trend, {"fast": [10, 20, 30, 50], "slow": [50, 100, 150, 200], "atr_stop": [2.0, 3.0, 4.0],
                       "direction": ["both", "long"], "trail_atr": [0, 3.0, 5.0]}, ("swing", "position", "day")),
    Family("donchian_breakout", "Breakouts beyond the prior N-bar range continue (time-series momentum).",
           donchian_breakout, {"entry_n": [20, 40, 55, 80], "exit_n": [10, 20], "atr_stop": [2.0, 3.0],
                               "direction": ["both", "long"]}, ("swing", "position", "day")),
    Family("bollinger_reversion", "In low-ADX (ranging) regimes, closes outside the bands revert to the mean.",
           bollinger_reversion, {"n": [20, 30], "k": [2.0, 2.5], "adx_max": [20, 25], "atr_stop": [1.5, 2.5],
                                 "direction": ["both"], "limit_off": [0, 0.001, 0.003]}, ("intraday", "day", "scalping")),
    Family("rsi_pullback", "Short-term oversold pullbacks within a long-term trend resume the trend.",
           rsi_pullback, {"rsi_n": [2, 3, 5], "lo": [10, 20], "trend_n": [100, 200], "atr_stop": [2.0, 3.0],
                          "direction": ["both", "long"]}, ("day", "swing", "intraday")),
    Family("squeeze_breakout", "Volatility contraction precedes expansion; band breakouts after squeezes follow through.",
           squeeze_breakout, {"n": [20], "lookback": [100, 200], "squeeze_pct": [0.1, 0.2], "atr_stop": [1.5, 2.0],
                              "tp_atr": [3.0, 5.0], "direction": ["both"], "tp_frac": [0, 0.5]}, ("intraday", "day", "swing")),
    Family("ts_momentum", "Significant trailing returns (vol-scaled) predict same-sign forward returns.",
           ts_momentum, {"lookback": [24, 48, 96, 168], "z": [0.5, 1.0], "atr_stop": [2.5, 4.0],
                         "direction": ["both", "long"]}, ("swing", "position")),
    Family("opening_range", "Breakouts of the session opening range continue intraday.",
           opening_range, {"or_bars": [2, 3, 6], "window_bars": [6, 12], "max_hold": [12, 24], "stop_frac": [0.5, 1.0],
                           "direction": ["both"]}, ("intraday", "day", "scalping")),
    Family("zscore_reversion", "Statistical mean reversion: large z-score deviations from a rolling mean revert.",
           zscore_reversion, {"n": [20, 50, 100], "z_in": [2.0, 2.5], "z_out": [0.0, 0.5], "atr_stop": [2.0, 3.0],
                              "direction": ["both"]}, ("scalping", "intraday", "day")),
    Family("mtf_pullback", "Multi-timeframe confluence: pullbacks to the fast EMA inside a higher-timeframe trend resume it.",
           mtf_pullback, {"fast": [10, 20, 30], "htf_mult": [4, 8], "atr_stop": [1.5, 2.5], "tp_atr": [2.0, 4.0],
                          "direction": ["both", "long"]}, ("intraday", "day", "swing")),
    Family("volume_breakout", "Range breakouts confirmed by abnormal volume carry information and continue.",
           volume_breakout, {"n": [20, 40], "vol_mult": [1.5, 2.5], "atr_stop": [1.5, 2.5], "tp_atr": [3.0, 6.0],
                             "direction": ["both"]}, ("intraday", "day", "swing")),
]}


def signals(family: str, df: pd.DataFrame, params: dict) -> pd.DataFrame:
    return FAMILIES[family].fn(df, params)


def neighbors(family: str, params: dict) -> list[dict]:
    """All parameter sets differing by one grid step in one numeric parameter."""
    g = FAMILIES[family].grid; out = []
    for k, vals in g.items():
        if k not in params or not isinstance(params[k], (int, float)) or isinstance(params[k], bool):
            continue
        try:
            j = vals.index(params[k])
        except ValueError:
            continue
        for jj in (j - 1, j + 1):
            if 0 <= jj < len(vals):
                q = dict(params); q[k] = vals[jj]; out.append(q)
    return out
