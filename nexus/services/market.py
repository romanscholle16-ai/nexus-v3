"""Market analysis / regime detection service: current causal regime label per market and timeframe."""
from __future__ import annotations
import numpy as np
from sqlalchemy import select
from ..core.db import session, MarketRegime, get_settings, audit
from ..data import store
from ..features.indicators import adx, realized_vol, rolling_pct_rank, regime

REGIME_TFS = ("1h", "4h", "1d")


def analyse(instrument: str, tf: str) -> dict | None:
    ds = store.latest_clean(instrument, tf)
    if ds is None:
        return None
    df = store.load_clean(ds)
    if len(df) < 300:
        return None
    lab = regime(df)
    a = adx(df, 14); vr = rolling_pct_rank(realized_vol(df["close"], 20), 500)
    ts = df.index[-1]
    ret20 = float(df["close"].iloc[-1] / df["close"].iloc[-21] - 1) if len(df) > 21 else None
    row = {"instrument": instrument, "timeframe": tf, "bar_ts": ts.to_pydatetime().replace(tzinfo=None),
           "regime": str(lab.iloc[-1]), "adx": None if np.isnan(a.iloc[-1]) else float(a.iloc[-1]),
           "vol_pct": None if np.isnan(vr.iloc[-1]) else float(vr.iloc[-1]),
           "trend_dir": int(np.sign(ret20)) if ret20 is not None else 0, "ret_20": ret20}
    with session() as s:
        if not s.scalars(select(MarketRegime).where(MarketRegime.instrument == instrument, MarketRegime.timeframe == tf,
                                                    MarketRegime.bar_ts == row["bar_ts"])).first():
            s.add(MarketRegime(**row))
    row["bar_ts"] = row["bar_ts"].isoformat()
    return row


def analyse_all() -> dict:
    st = get_settings(); out = []
    for pf in ("crypto", "index"):
        for inst in st["markets"][pf]:
            for tf in REGIME_TFS:
                r = analyse(inst, tf)
                if r:
                    out.append(r)
    audit("market_analysis", "regimes_updated", {"n": len(out)})
    return {"regimes": out}


def current() -> dict[tuple[str, str], str]:
    """Latest regime label per (instrument, timeframe)."""
    with session() as s:
        rows = list(s.scalars(select(MarketRegime).order_by(MarketRegime.bar_ts)))
    return {(r.instrument, r.timeframe): r.regime for r in rows}
