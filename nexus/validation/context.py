"""Research context: dataset + funding + regimes + fixed chronological split for one instrument/tf."""
from __future__ import annotations
import datetime as dt, hashlib, json
from dataclasses import dataclass
from functools import lru_cache
import pandas as pd
from ..core.db import session, SplitPlan, get_settings
from ..data import store
from ..features.indicators import regime
from ..specs.specs import get_spec, Spec
from ..backtest.engine import BTConfig

TRAIN_FRAC, VALID_FRAC = 0.6, 0.2
MIN_BARS = 1500


@dataclass
class Ctx:
    instrument: str
    tf: str
    portfolio: str
    df: pd.DataFrame
    funding: pd.Series | None
    regimes: pd.Series
    spec: Spec
    dataset_id: int
    dataset_sha: str
    train_end: pd.Timestamp
    valid_end: pd.Timestamp
    cfg: BTConfig

    def window(self, part: str) -> tuple[pd.Timestamp, pd.Timestamp]:
        s, e = self.df.index[0], self.df.index[-1]
        return {"train": (s, self.train_end), "valid": (self.train_end, self.valid_end),
                "trainvalid": (s, self.valid_end), "holdout": (self.valid_end, e), "all": (s, e)}[part]


def split_plan(instrument: str, tf: str, idx: pd.DatetimeIndex) -> tuple[pd.Timestamp, pd.Timestamp]:
    key = f"{instrument}:{tf}"
    with session() as s:
        sp = s.get(SplitPlan, key)
        if sp is None:
            n = len(idx)
            sp = SplitPlan(key=key, train_end=idx[int(n * TRAIN_FRAC)].to_pydatetime(),
                           valid_end=idx[int(n * (TRAIN_FRAC + VALID_FRAC))].to_pydatetime())
            s.add(sp)
        return pd.Timestamp(sp.train_end), pd.Timestamp(sp.valid_end)


_cache: dict = {}


def load_ctx(instrument: str, tf: str) -> Ctx | None:
    ds = store.latest_clean(instrument, tf)
    if ds is None or ds.rows < MIN_BARS:
        return None
    key = (instrument, tf, ds.id)
    if key in _cache:
        return _cache[key]
    spec = get_spec(instrument)
    df = store.load_clean(ds)
    fund = None
    if spec.is_perp:
        fds = store.latest_clean(instrument, "", "funding")
        fund = store.load_clean(fds)["rate"] if fds else None
    te, ve = split_plan(instrument, tf, df.index)
    st = get_settings()
    alloc = st["account"]["allocation"][spec.portfolio]
    cfg = BTConfig(capital=st["account"]["starting_balance"] * alloc, risk_per_trade=st["risk"]["max_trade_risk"],
                   max_margin_frac=st["risk"]["max_margin_utilization"])
    ctx = Ctx(instrument, tf, spec.portfolio, df, fund, regime(df), spec, ds.id, ds.sha256, te, ve, cfg)
    _cache.clear(); _cache[key] = ctx   # keep memory bounded: one context at a time
    return ctx


def fingerprint(family: str, instrument: str, tf: str, params: dict) -> str:
    return hashlib.sha256(json.dumps([family, instrument, tf, params], sort_keys=True).encode()).hexdigest()[:32]
