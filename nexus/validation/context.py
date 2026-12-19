"""Research context: dataset + funding + regimes + fixed chronological split for one instrument/tf."""
from __future__ import annotations
import datetime as dt, hashlib, json
from dataclasses import dataclass
from functools import lru_cache
import pandas as pd
from ..core.db import session, Dataset, SplitPlan, get_settings
from ..data import store
from ..features.indicators import regime
from ..specs.specs import get_spec, Spec
from ..backtest.engine import BTConfig

TRAIN_FRAC = 0.75   # of the pre-holdout span; the rest is validation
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


def holdout_start(portfolio: str) -> pd.Timestamp:
    """ONE calendar holdout start per portfolio, shared by every instrument and timeframe, fixed
    at first use. No timeframe can ever train on another timeframe's holdout period."""
    key = f"HOLDOUT:{portfolio}"
    with session() as s:
        sp = s.get(SplitPlan, key)
        if sp is None:
            days = get_settings()["qualification"]["holdout_days"][portfolio]
            h = (pd.Timestamp.now('UTC').tz_localize(None).normalize() - pd.Timedelta(days=days)).to_pydatetime()
            sp = SplitPlan(key=key, train_end=h, valid_end=h); s.add(sp)
        return pd.Timestamp(sp.valid_end)


def split_plan(instrument: str, tf: str, idx: pd.DatetimeIndex, portfolio: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    key = f"{instrument}:{tf}"
    h = holdout_start(portfolio)
    with session() as s:
        sp = s.get(SplitPlan, key)
        if sp is None:
            pre = idx[idx < h]
            if len(pre) < MIN_BARS:
                return None, None
            sp = SplitPlan(key=key, train_end=pre[int(len(pre) * TRAIN_FRAC)].to_pydatetime(), valid_end=h.to_pydatetime())
            s.add(sp)
        return pd.Timestamp(sp.train_end), pd.Timestamp(sp.valid_end)


_cache: dict = {}


def load_ctx(instrument: str, tf: str, dataset_id: int | None = None) -> Ctx | None:
    """Context on the latest clean dataset, or on a specific (immutable) dataset version for reproduction."""
    if dataset_id is None:
        ds = store.latest_clean(instrument, tf)
    else:
        from pathlib import Path
        with session() as s:
            ds = s.get(Dataset, dataset_id)
        if ds is None or ds.validation_status == "archived" or not Path(ds.path).exists():
            return None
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
    te, ve = split_plan(instrument, tf, df.index, spec.portfolio)
    if te is None:
        return None
    st = get_settings()
    alloc = st["account"]["allocation"][spec.portfolio]
    cfg = BTConfig(capital=st["account"]["starting_balance"] * alloc, risk_per_trade=st["risk"]["max_trade_risk"],
                   max_margin_frac=st["risk"]["max_margin_utilization"])
    ctx = Ctx(instrument, tf, spec.portfolio, df, fund, regime(df), spec, ds.id, ds.sha256, te, ve, cfg)
    _cache.clear(); _cache[key] = ctx   # keep memory bounded: one context at a time
    return ctx


def fingerprint(family: str, instrument: str, tf: str, params: dict) -> str:
    return hashlib.sha256(json.dumps([family, instrument, tf, params], sort_keys=True).encode()).hexdigest()[:32]
