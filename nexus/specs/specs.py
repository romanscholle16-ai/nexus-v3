"""Versioned BTCC instrument specification access.

Each field is {"value", "status", "source"}. Status in VERIFIED | UNVERIFIED |
CONSERVATIVE_ESTIMATE | NOT_APPLICABLE. Research may run on estimates; final
qualification (Stage 12) requires every critical field VERIFIED or NOT_APPLICABLE.
Changes are made by appending a new version (never editing old ones); git history
of btcc_specs.json is the change log.
"""
from __future__ import annotations
import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

SPEC_FILE = Path(__file__).with_name("btcc_specs.json")
CRITICAL_FIELDS = ["product_type", "contract_size", "tick_size", "min_qty", "qty_step", "maker_fee",
                   "taker_fee", "max_leverage", "maintenance_margin_rate", "funding",
                   "overnight_financing", "trading_hours"]
OK_STATUSES = {"VERIFIED", "NOT_APPLICABLE"}


@dataclass(frozen=True)
class Spec:
    symbol: str
    portfolio: str
    version: int
    effective_date: str
    contract_size: float
    tick_size: float
    min_qty: float
    qty_step: float
    maker_fee: float
    taker_fee: float
    max_leverage: float
    mmr: float
    spread_bps: float
    funding: dict | None
    financing: dict | None
    raw: dict = field(repr=False, default_factory=dict)

    @property
    def is_perp(self) -> bool:
        return self.funding is not None

    def verification(self) -> dict:
        out = {f: self.raw[f]["status"] for f in CRITICAL_FIELDS}
        unverified = [f for f, s in out.items() if s not in OK_STATUSES]
        return {"fields": out, "unverified": unverified, "fully_verified": not unverified}


@lru_cache(maxsize=1)
def _load() -> dict:
    return json.loads(SPEC_FILE.read_text())


def get_spec(symbol: str, version: int | None = None) -> Spec:
    inst = _load()["instruments"][symbol]
    vers = inst["versions"]
    v = vers[-1] if version is None else next(x for x in vers if x["version"] == version)
    g = lambda k: v[k]["value"]
    return Spec(symbol=symbol, portfolio=inst["portfolio"], version=v["version"],
                effective_date=v["effective_date"], contract_size=g("contract_size"),
                tick_size=g("tick_size"), min_qty=g("min_qty"), qty_step=g("qty_step"),
                maker_fee=g("maker_fee"), taker_fee=g("taker_fee"), max_leverage=g("max_leverage"),
                mmr=g("maintenance_margin_rate"), spread_bps=g("spread_bps"),
                funding=g("funding"), financing=(g("overnight_financing") or None), raw=v)


def all_symbols() -> list[str]:
    return list(_load()["instruments"].keys())


def spec_document() -> dict:
    return _load()
