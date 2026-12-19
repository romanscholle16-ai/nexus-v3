"""Versioned BTCC instrument specification registry.

Base versions live in btcc_specs.json (git history = change log). Manual verifications made in
the dashboard are appended as new versions in the `spec_versions` table; the highest version
wins. Each field is {"value", "status", "source"}. Research may run on estimates/reference
values; final qualification requires every CRITICAL field VERIFIED (or a sourced NOT_APPLICABLE).
"""
from __future__ import annotations
import copy, datetime as dt, json, time
from dataclasses import dataclass, field
from pathlib import Path

SPEC_FILE = Path(__file__).with_name("btcc_specs.json")
CRITICAL_FIELDS = ["btcc_symbol", "product_category", "contract_size", "tick_size", "min_qty", "qty_step", "maker_fee",
                   "taker_fee", "max_leverage", "margin_tiers", "liquidation_fee", "funding", "rollover",
                   "overnight_financing", "trading_hours"]
OK_STATUSES = {"VERIFIED", "NOT_APPLICABLE"}
STALE_DAYS = 90
_cache = {"t": 0.0, "doc": None}


def _merged() -> dict:
    if _cache["doc"] is not None and time.time() - _cache["t"] < 30:
        return _cache["doc"]
    doc = json.loads(SPEC_FILE.read_text())
    try:
        from ..core.db import session, SpecVersion
        from sqlalchemy import select
        with session() as s:
            for r in s.scalars(select(SpecVersion).order_by(SpecVersion.symbol, SpecVersion.version)):
                inst = doc["instruments"].get(r.symbol)
                if inst is not None and r.version > inst["versions"][-1]["version"]:
                    inst["versions"].append(json.loads(r.data))
    except Exception:
        pass
    _cache.update(t=time.time(), doc=doc)
    return doc


def invalidate():
    _cache["doc"] = None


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
    liq_fee: float = 0.0
    max_qty: float | None = None
    margin_tiers: tuple = ()
    rollover: dict | None = None
    product_category: str = ""
    raw: dict = field(repr=False, default_factory=dict)

    @property
    def is_perp(self) -> bool:
        return self.funding is not None

    def mmr_for(self, notional: float) -> float:
        """Maintenance margin rate of the tier that contains this notional (pessimistic default)."""
        for t in self.margin_tiers:
            if t.get("max_notional") is None or notional <= t["max_notional"]:
                return float(t["mmr"])
        return self.mmr

    def verification(self) -> dict:
        out, unverified, stale = {}, [], []
        now = dt.datetime.now(dt.timezone.utc)
        for f in CRITICAL_FIELDS:
            fld = self.raw.get(f) or {"status": "UNAVAILABLE"}
            out[f] = fld["status"]
            if fld["status"] not in OK_STATUSES:
                unverified.append(f)
            elif fld["status"] == "VERIFIED" and fld.get("verified_at"):
                try:
                    if (now - dt.datetime.fromisoformat(fld["verified_at"].replace("Z", "+00:00"))).days > STALE_DAYS:
                        stale.append(f)
                except ValueError:
                    stale.append(f)
        missing = [f for f in CRITICAL_FIELDS if (self.raw.get(f) or {}).get("status") in ("UNAVAILABLE", "UNVERIFIED")]
        return {"fields": out, "unverified": unverified, "stale": stale, "missing": missing,
                "fully_verified": not unverified and not stale}


def get_spec(symbol: str, version: int | None = None) -> Spec:
    inst = _merged()["instruments"][symbol]
    vers = inst["versions"]
    v = vers[-1] if version is None else next(x for x in vers if x["version"] == version)
    g = lambda k, d=None: (v.get(k) or {}).get("value", d)
    tiers = tuple(g("margin_tiers") or ({"max_notional": None, "mmr": g("maintenance_margin_rate"), "max_leverage": g("max_leverage")},))
    return Spec(symbol=symbol, portfolio=inst["portfolio"], version=v["version"],
                effective_date=v["effective_date"], contract_size=g("contract_size"),
                tick_size=g("tick_size"), min_qty=g("min_qty"), qty_step=g("qty_step"),
                maker_fee=g("maker_fee"), taker_fee=g("taker_fee"), max_leverage=g("max_leverage"),
                mmr=g("maintenance_margin_rate"), spread_bps=g("spread_bps"),
                funding=g("funding"), financing=(g("overnight_financing") or None), liq_fee=g("liquidation_fee", 0.015) or 0.015,
                max_qty=g("max_qty"), margin_tiers=tiers, rollover=g("rollover"), product_category=g("product_category", "") or "",
                raw=v)


def all_symbols() -> list[str]:
    return list(_merged()["instruments"].keys())


def spec_document() -> dict:
    return _merged()


def record_verification(symbol: str, updates: dict, verified_by: str = "dashboard") -> int:
    """Append a new version where each given field is set to VERIFIED with its source.
    updates: {field: {"value": ..., "source_url": "https://www.btcc.com/...", "quote": "exact text"}}
    or {field: {"status": "NOT_APPLICABLE", "source_url":..., "quote":...}}."""
    from ..core.db import session, SpecVersion, audit
    inst = _merged()["instruments"][symbol]
    v = copy.deepcopy(inst["versions"][-1])
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    for f, u in updates.items():
        src, quote = (u.get("source_url") or "").strip(), (u.get("quote") or "").strip()
        if not src.startswith("https://") or "btcc.com" not in src or len(quote) < 5:
            raise ValueError(f"{f}: an official btcc.com https source URL and the quoted text are required")
        status = u.get("status", "VERIFIED")
        if status not in ("VERIFIED", "NOT_APPLICABLE"):
            raise ValueError("status must be VERIFIED or NOT_APPLICABLE")
        old = v.get(f) or {}
        v[f] = {**old, "value": u.get("value", old.get("value")), "status": status,
                "source": f"{src} :: \"{quote}\"", "verified_at": now, "verified_by": verified_by}
    v["version"] += 1; v["effective_date"] = now[:10]; v["retrieved_at"] = now
    v["change_note"] = f"manual verification of {sorted(updates)}"
    v["last_verified"] = {"value": now, "status": "VERIFIED", "source": "manual verification"}
    with session() as s:
        s.add(SpecVersion(symbol=symbol, version=v["version"], data=json.dumps(v), verified_by=verified_by))
    invalidate(); audit("specs", "verification_recorded", {"symbol": symbol, "fields": sorted(updates), "version": v["version"]})
    return v["version"]
