"""Execution cost model. Every function is pure and independently tested (tests/test_costs.py).

Sign convention: side = +1 long, -1 short. Costs are returned as positive numbers = money paid.
"""
from __future__ import annotations
import datetime as dt
from dataclasses import dataclass
from ..specs.specs import Spec

SLIPPAGE_BPS_BY_TF = {"1m": 3.0, "3m": 2.5, "5m": 2.0, "15m": 1.5, "30m": 1.5, "1h": 1.0, "4h": 1.0, "12h": 1.0, "1d": 1.0}


@dataclass(frozen=True)
class CostModel:
    taker_fee: float
    maker_fee: float
    spread_bps: float
    slippage_bps: float
    mult: float = 1.0          # stress multiplier (Stage 6)

    @classmethod
    def from_spec(cls, spec: Spec, tf: str, mult: float = 1.0) -> "CostModel":
        return cls(spec.taker_fee, spec.maker_fee, spec.spread_bps, SLIPPAGE_BPS_BY_TF[tf], mult)

    def market_fill(self, ref_price: float, side: int) -> float:
        """Price paid for a market order: half the spread plus slippage, against us."""
        adj = (self.spread_bps / 2 + self.slippage_bps) * 1e-4 * self.mult
        return ref_price * (1 + side * adj)

    def fee(self, notional: float, maker: bool = False) -> float:
        return abs(notional) * (self.maker_fee if maker else self.taker_fee) * self.mult

    def roundtrip_cost_per_unit(self, price: float, contract_size: float) -> float:
        """Estimated cost of entering and exiting 1 qty unit at market (for sizing)."""
        adj = (self.spread_bps + 2 * self.slippage_bps) * 1e-4 * self.mult
        return price * contract_size * (adj + 2 * self.taker_fee * self.mult)


def funding_payment(side: int, qty: float, contract_size: float, mark_price: float, rate: float) -> float:
    """Funding paid by the position (negative = received). Longs pay when rate > 0."""
    return side * qty * contract_size * mark_price * rate


def financing_charge(side: int, notional: float, financing: dict, rollover_day: dt.date) -> float:
    """Overnight financing for one rollover. Both sides are charged (conservative: no credit).
    Wednesday rollover is charged triple (covers the weekend)."""
    rate = financing["annual_rate_long"] if side > 0 else financing["annual_rate_short"]
    days = 3 if rollover_day.weekday() == 2 else 1
    return abs(notional) * rate / financing["day_count"] * days


def liquidation_price(side: int, entry: float, leverage: float, mmr: float) -> float:
    """Isolated margin: liquidation when loss = initial margin - maintenance margin."""
    return entry * (1 - side * (1.0 / leverage - mmr))


def round_qty(qty: float, step: float) -> float:
    if step <= 0:
        return qty
    n = int(qty / step + 1e-9)
    return round(n * step, 10)
