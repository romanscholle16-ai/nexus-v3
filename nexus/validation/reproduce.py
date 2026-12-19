"""Stage 9: independent reproduction.

1. Reload the dataset from disk and verify its content hash (provenance check).
2. Re-run the backtest from scratch and require bit-identical trades (determinism).
3. Recompute every trade's gross P&L and fees with an INDEPENDENT implementation (this module
   does not import the engine's cost functions) and reconcile final equity with the trade ledger.
"""
from __future__ import annotations
import hashlib
import numpy as np
import pandas as pd
from ..data import store
from ..data.store import VALIDATOR_VERSION
from .runner import run_window


MAKER_EXITS = ("take_profit", "take_profit_partial")


def _independent_trade_check(t: pd.Series, taker: float, maker: float, cs: float) -> tuple[float, float]:
    """Gross P&L and trading fees (excluding the separately reported liquidation fee) from first principles."""
    gross = (t.exit_price - t.entry_price) * t.qty * cs * (1 if t.side > 0 else -1)
    entry_rate = maker if getattr(t, "entry_type", "market") == "limit" else taker
    entry_fee = t.entry_price * t.qty * cs * entry_rate
    exit_rate = maker if t.exit_reason in MAKER_EXITS else taker
    exit_fee = t.exit_price * t.qty * cs * exit_rate
    return gross, entry_fee + exit_fee


def reproduce(ctx, family: str, params: dict) -> dict:
    out: dict = {}
    ds = store.latest_clean(ctx.instrument, ctx.tf)
    df = store.load_clean(ds)
    digest = hashlib.sha256(pd.util.hash_pandas_object(df).values.tobytes() + VALIDATOR_VERSION.encode()).hexdigest()
    out["dataset_hash_ok"] = digest == ctx.dataset_sha and ds.id == ctx.dataset_id
    r1, m1 = run_window(ctx, family, params, "all")
    r2, m2 = run_window(ctx, family, params, "all")
    t1, t2 = r1.trades_df(), r2.trades_df()
    out["deterministic"] = t1.equals(t2) and r1.equity.equals(r2.equity)
    sp = ctx.spec
    gd, fd = [], []
    for _, t in t1.iterrows():
        g, f = _independent_trade_check(t, sp.taker_fee, sp.maker_fee, sp.contract_size)
        gd.append(abs(g - t.gross_pnl)); fd.append(abs(f - t.fees))
    out["max_gross_diff"] = float(max(gd, default=0.0)); out["max_fee_diff"] = float(max(fd, default=0.0))
    if len(t1):   # liquidation fee: rate x liquidation price x size, reported apart from trading fees
        liq = t1[t1.exit_reason == "liquidation"]
        exp_liq = (liq.exit_price * liq.qty * sp.contract_size * sp.liq_fee).to_numpy()
        out["max_liq_fee_diff"] = float(np.max(np.abs(exp_liq - liq.liq_fee.to_numpy()), initial=0.0))
    else:
        out["max_liq_fee_diff"] = 0.0
    ledger_end = ctx.cfg.capital + (t1["net_pnl"].sum() if len(t1) else 0.0)
    out["ledger_end"] = float(ledger_end); out["equity_end"] = float(r1.equity.iloc[-1])
    out["ledger_diff"] = abs(ledger_end - out["equity_end"])
    out["passed"] = bool(out["dataset_hash_ok"] and out["deterministic"] and out["max_gross_diff"] < 1e-6
                         and out["max_fee_diff"] < 1e-6 and out["max_liq_fee_diff"] < 1e-6 and out["ledger_diff"] < 1e-6)
    out["reason"] = "" if out["passed"] else "reproduction mismatch: " + ", ".join(
        k for k in ("dataset_hash_ok", "deterministic") if not out[k]) + \
        (f" gross/fee/ledger diffs {out['max_gross_diff']:.2e}/{out['max_fee_diff']:.2e}/{out['ledger_diff']:.2e}")
    return out
