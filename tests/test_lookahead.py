"""Adversarial look-ahead tests: deliberately leaky code must be caught; real code must pass."""
import numpy as np, pandas as pd, pytest
from conftest import random_walk, make_df
from nexus.strategies.families import FAMILIES, signals
from nexus.validation.compat import truncation_invariant
from nexus.features import indicators as I


@pytest.mark.parametrize("family", list(FAMILIES))
def test_every_family_is_causal(family):
    df = random_walk(1500, seed=4, freq="15min")
    p = {k: v[0] for k, v in FAMILIES[family].grid.items()}
    assert truncation_invariant(df, family, p, n_checks=5)


def test_leaky_strategy_is_detected(monkeypatch):
    from nexus.strategies import families as F
    def leaky(df, p):   # uses tomorrow's close
        sig = np.sign(df.close.shift(-1) - df.close).fillna(0).astype(int).to_numpy()
        return F._frame(df, sig, I.atr(df, 14))
    monkeypatch.setitem(F.FAMILIES, "leaky", F.Family("leaky", "", leaky, {"x": [1]}, ("day",)))
    assert not truncation_invariant(random_walk(800), "leaky", {"x": 1})


def test_future_regime_leak_detected(monkeypatch):
    from nexus.strategies import families as F
    def leaky2(df, p):   # centred rolling window = future data
        m = df.close.rolling(21, center=True).mean()
        return F._frame(df, np.where(df.close > m, 1, 0), I.atr(df, 14))
    monkeypatch.setitem(F.FAMILIES, "leaky2", F.Family("leaky2", "", leaky2, {"x": [1]}, ("day",)))
    assert not truncation_invariant(random_walk(800), "leaky2", {"x": 1})


@pytest.mark.parametrize("fn", [lambda d: I.ema(d.close, 20), lambda d: I.atr(d, 14), lambda d: I.rsi(d.close, 14),
                                lambda d: I.adx(d, 14), lambda d: I.zscore(d.close, 30), lambda d: I.donchian_prior(d, 20)[0],
                                lambda d: I.rolling_pct_rank(d.close, 100), lambda d: I.regime(d)])
def test_indicators_causal(fn):
    df = random_walk(1200, seed=9)
    full = fn(df); part = fn(df.iloc[:700])
    pd.testing.assert_series_equal(full.iloc[:700], part, check_names=False)


def test_engine_cannot_trade_on_signal_bar(flat_spec):
    from nexus.backtest.engine import run_backtest, BTConfig
    # huge jump happens during bar 2; signal raised at bar 2 close must fill at bar 3 open (after the jump)
    df = make_df([[100] * 4, [100] * 4, [100, 150, 100, 150], [150, 151, 149, 150], [150] * 4])
    sig = pd.DataFrame({"signal": [0, 0, 1, 1, 1], "stop_dist": [5.0] * 5, "tp_dist": np.nan}, index=df.index)
    t = run_backtest(df, sig, flat_spec, "1h", BTConfig(capital=1000, risk_per_trade=0.01)).trades[0]
    assert t.entry_ts == df.index[3] and t.entry_price > 150


def test_incomplete_candles_dropped_from_yahoo():
    import json, datetime as dt
    from nexus.data.store import _parse_yahoo
    ts = [1704897000, 1704900600, 1704904200]   # 2024-01-10 14:30, 15:30, 16:30 UTC (09:30.. ET)
    blob = json.dumps({"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [{
        "open": [1, 2, 3], "high": [1, 2, 3], "low": [1, 2, 3], "close": [1, 2, 3], "volume": [1, 1, 1]}]}}]}}).encode()
    retrieved = dt.datetime(2024, 1, 10, 17, 0)   # last bar (16:30-17:30) still forming
    df = _parse_yahoo(blob, "1h", retrieved)
    assert len(df) == 2
