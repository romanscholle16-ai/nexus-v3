"""Account-level risk management. Sizing is from stop distance and risk budget, never leverage."""
from __future__ import annotations
from dataclasses import dataclass
import datetime as dt
from ..backtest.costs import CostModel, round_qty, liquidation_price
from ..specs.specs import Spec


@dataclass
class SizeResult:
    qty: float
    risk_amount: float
    margin: float
    leverage: float
    liq_price: float
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.qty > 0


def size_position(equity: float, risk_frac: float, entry: float, stop_dist: float, side: int, spec: Spec,
                  cm: CostModel, lev_cap: float, max_margin_frac: float, open_risk: float = 0.0,
                  max_open_risk_frac: float = 1.0, margin_in_use: float = 0.0) -> SizeResult:
    if equity <= 0 or stop_dist <= 0 or entry <= 0:
        return SizeResult(0, 0, 0, 0, 0, "invalid inputs")
    cs = spec.contract_size
    budget = min(equity * risk_frac, equity * max_open_risk_frac - open_risk)
    if budget <= 0:
        return SizeResult(0, 0, 0, 0, 0, "open risk limit reached")
    per_unit = stop_dist * cs + cm.roundtrip_cost_per_unit(entry, cs)
    qty = round_qty(budget / per_unit, spec.qty_step)
    lev = min(lev_cap, spec.max_leverage)
    free_margin = equity * max_margin_frac - margin_in_use
    qty = min(qty, round_qty(max(free_margin, 0) * lev / (entry * cs), spec.qty_step))
    if qty < spec.min_qty:
        need = spec.min_qty * per_unit
        return SizeResult(0, 0, 0, lev, 0, f"min order {spec.min_qty} needs risk ${need:.2f} > budget ${budget:.2f} "
                                           f"(or margin insufficient); rejected - risk is never increased")
    liq = liquidation_price(side, entry, lev, spec.mmr_for(entry * qty * cs))   # same tiered MMR as the engine
    stop = entry - side * stop_dist
    if (side > 0 and liq >= stop) or (side < 0 and liq <= stop):
        return SizeResult(0, 0, 0, lev, liq, "liquidation price inside stop distance")
    return SizeResult(qty, qty * cs * stop_dist, entry * qty * cs / lev, lev, liq)


def limit_breaches(equity: float, peak: float, day_start: float, week_start: float, limits: dict) -> list[str]:
    out = []
    if day_start > 0 and (day_start - equity) / day_start >= limits["max_daily_loss"]:
        out.append(f"daily loss limit {limits['max_daily_loss']:.1%}")
    if week_start > 0 and (week_start - equity) / week_start >= limits["max_weekly_loss"]:
        out.append(f"weekly loss limit {limits['max_weekly_loss']:.1%}")
    if peak > 0 and (peak - equity) / peak >= limits["max_drawdown_suspend"]:
        out.append(f"drawdown suspension {limits['max_drawdown_suspend']:.1%}")
    return out


def portfolio_gate(open_positions: list[dict], cand: dict, equity: float, limits: dict,
                   corr: dict | None = None) -> str:
    """Account-level admission check for a new position. Returns '' if allowed, else the reason.
    open_positions / cand: {"instrument", "side", "risk"} (risk in account currency)."""
    if len(open_positions) >= limits.get("max_positions", 3):
        return f"max simultaneous positions ({limits.get('max_positions', 3)}) reached"
    same = [p for p in open_positions if p["instrument"] == cand["instrument"]]
    if len(same) >= limits.get("max_positions_per_instrument", 1):
        return f"already {len(same)} position(s) in {cand['instrument']}"
    inst_risk = sum(p["risk"] for p in same) + cand["risk"]
    if inst_risk > equity * limits.get("max_instrument_risk", 0.01) + 1e-9:
        return f"instrument concentration: {inst_risk:.2f} > {limits.get('max_instrument_risk', 0.01):.1%} of equity"
    total = sum(p["risk"] for p in open_positions) + cand["risk"]
    if total > equity * limits["max_open_risk"] + 1e-9:
        return f"combined open risk {total:.2f} > {limits['max_open_risk']:.1%} of equity"
    # correlated cluster: same-direction exposure in highly correlated instruments counts together
    thr = limits.get("correlation_threshold", 0.7)
    corr = corr or {}
    def rho(a, b):
        if a == b:
            return 1.0
        return (corr.get(a, {}) or {}).get(b, 1.0 if _same_asset_class(a, b) else 0.0)   # unknown -> conservative
    cluster = cand["risk"] + sum(p["risk"] for p in open_positions
                                 if p["side"] == cand["side"] and rho(p["instrument"], cand["instrument"]) >= thr)
    if cluster > equity * limits.get("max_cluster_risk", 0.01) + 1e-9:
        return f"correlated cluster risk {cluster:.2f} > {limits.get('max_cluster_risk', 0.01):.1%} of equity"
    return ""


def _same_asset_class(a: str, b: str) -> bool:
    crypto = {"BTCUSDT", "ETHUSDT", "SOLUSDT"}
    return (a in crypto) == (b in crypto)


def risk_multiplier(allocation_weight: float | None, n_strategies: int) -> float:
    """Risk-adjusted allocation: strategy risk = max_trade_risk x multiplier, multiplier in [0.25, 1].
    Never above 1: allocation can only REDUCE risk below the configured per-trade limit."""
    if not allocation_weight or n_strategies <= 0:
        return 1.0
    return float(min(1.0, max(0.25, allocation_weight * n_strategies)))
