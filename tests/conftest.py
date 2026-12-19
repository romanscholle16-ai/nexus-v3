import os, sys, tempfile, pathlib
_home = tempfile.mkdtemp(prefix="nexus_test_")
os.environ["NEXUS_HOME"] = _home
os.environ["NEXUS_DATABASE_URL"] = f"sqlite:///{_home}/var/test.db"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import numpy as np, pandas as pd, pytest


def make_df(prices_ohlc, start="2024-01-01", freq="1h"):
    idx = pd.date_range(start, periods=len(prices_ohlc), freq=freq)
    df = pd.DataFrame(prices_ohlc, columns=["open", "high", "low", "close"], index=idx, dtype=float)
    df["volume"] = 1000.0
    return df


@pytest.fixture
def flat_spec():
    """Deterministic spec for hand calculations (replaces only numeric fields)."""
    from dataclasses import replace
    from nexus.specs.specs import get_spec
    return replace(get_spec("BTCUSDT"), taker_fee=0.001, maker_fee=0.0005, spread_bps=10.0, min_qty=0.01,
                   qty_step=0.01, contract_size=1.0, max_leverage=100, mmr=0.01)


def random_walk(n=3000, seed=1, freq="1h"):
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.003, n)))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.003, n)))
    df = pd.DataFrame({"open": o, "high": h, "low": l, "close": c, "volume": rng.uniform(100, 1000, n)},
                      index=pd.date_range("2023-01-01", periods=n, freq=freq))
    return df
