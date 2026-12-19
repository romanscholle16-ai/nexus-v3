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
    liq = liquidation_price(side, entry, lev, spec.mmr)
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
