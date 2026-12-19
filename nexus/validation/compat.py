"""Stage 10: real-time compatibility gate. Hard checks must all pass; the score is informational."""
from __future__ import annotations
import numpy as np
import pandas as pd
from ..strategies.families import signals
from ..data.sources import OKX_INST, OKX_BAR
from .runner import run_window

HARD = {"live_inputs", "causal_signals", "order_size", "costs_represented", "liquidity", "live_bid_ask"}


def truncation_invariant(df: pd.DataFrame, family: str, params: dict, n_checks: int = 4) -> bool:
    """Signals computed on a prefix must equal signals computed on the full series for that prefix."""
    full = signals(family, df, params)
    rng = np.random.default_rng(3)
    for cut in rng.integers(len(df) // 3, len(df) - 1, size=n_checks):
        part = signals(family, df.iloc[:cut], params)
        a, b = full.iloc[:cut], part
        if not a["signal"].equals(b["signal"]):
            return False
        if not np.allclose(a["stop_dist"].to_numpy(), b["stop_dist"].to_numpy(), equal_nan=True):
            return False
    return True


def compatibility(ctx, family: str, params: dict) -> dict:
    checks: dict[str, dict] = {}
    crypto = ctx.portfolio == "crypto"
    checks["live_inputs"] = {"ok": crypto and ctx.instrument in OKX_INST and ctx.tf in OKX_BAR,
                             "detail": "OKX confirmed candles for this timeframe" if crypto else
                             "index: only unofficial delayed Yahoo last-price feed available; no BTCC feed reachable"}
    tail = ctx.df.iloc[-min(len(ctx.df), 4000):]
    checks["causal_signals"] = {"ok": truncation_invariant(tail, family, params), "detail": "prefix-truncation invariance"}
    checks["signal_timing"] = {"ok": True, "detail": "signals at bar close, fills at next bar open (engine contract)"}
    res, m = run_window(ctx, family, params, "all")
    rej = res.rejected or {}
    attempts = m.get("n_trades", 0) + sum(rej.values())
    rej_frac = (rej.get("min_qty", 0) + rej.get("margin", 0)) / attempts if attempts else 1.0
    checks["order_size"] = {"ok": m.get("n_trades", 0) > 0 and rej_frac <= 0.25,
                            "detail": f"{rej_frac:.0%} of entries rejected by min order size/margin at ${ctx.cfg.capital:.0f} capital, {ctx.cfg.risk_per_trade:.2%} risk"}
    v = ctx.spec.verification()
    checks["product_model"] = {"ok": v["fully_verified"], "detail": f"unverified BTCC fields: {v['unverified']}"}
    carry = (res.funding_source.startswith("historical") if ctx.spec.is_perp else bool(ctx.spec.financing))
    checks["costs_represented"] = {"ok": carry, "detail": f"fees+spread+slippage; carry: {res.funding_source if ctx.spec.is_perp else 'financing model'}"}
    t = res.trades_df()
    if len(t):
        notional = (t["entry_price"] * t["qty"] * ctx.spec.contract_size).median()
        bar_notional = (ctx.df["volume"] * ctx.df["close"]).median()
        ratio = notional / bar_notional if bar_notional > 0 else (0 if not crypto else 1)
    else:
        ratio = 1.0
    liq_ok = ratio < 0.001 if crypto else True
    checks["liquidity"] = {"ok": bool(liq_ok), "detail": f"median order / median bar notional = {ratio:.2e}" if crypto else
                           "index volume from cash index is not tradable volume; assumed deep (unverified)"}
    checks["realistic_execution"] = {"ok": m.get("avg_bars_held", 0) >= 3,
                                     "detail": f"avg holding {m.get('avg_bars_held', 0):.1f} bars (bar model unreliable below 3)"}
    checks["live_bid_ask"] = {"ok": crypto, "detail": "OKX best bid/ask (proxy for BTCC)" if crypto else
                              "no real-time bid/ask source for index products available -> cannot paper trade honestly"}
    checks["paper_reproducible"] = {"ok": crypto, "detail": "paper engine uses same signal code on live confirmed candles"}
    score = float(np.mean([c["ok"] for c in checks.values()]))
    failed_hard = [k for k in HARD if not checks[k]["ok"]]
    return {"checks": checks, "score": score, "passed": not failed_hard,
            "reason": "" if not failed_hard else f"failed hard checks: {failed_hard}"}
