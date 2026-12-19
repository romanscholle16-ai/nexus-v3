"""BTCC execution-modelling / spec monitor: reports verification status, staleness and whether the
official BTCC pages are reachable. It NEVER changes a spec value automatically: values change only
through the manual, source-cited verification workflow (specs.record_verification)."""
from __future__ import annotations
import requests
from ..core.db import audit
from ..specs.specs import all_symbols, get_spec

BTCC_URLS = ["https://www.btcc.com/en-CA/fees",                                   # fee schedule (user-supplied)
             "https://www.btcc.com/en-CA/support-center/detail/22348642432025",
             "https://www.btcc.com/en-CA/support-center/detail/50574140919193",
             "https://www.btcc.com/en-US/support-center/detail/25537056593817",
             "https://www.btcc.com/en-US/support-center/detail/63062361326745"]


def probe(urls=BTCC_URLS, timeout=15) -> list[dict]:
    from ..data.sources import UA, _health, flush_health
    out = []
    for u in urls:
        try:
            r = requests.get(u, headers=UA, timeout=timeout)
            ok = r.status_code == 200
            _health(u, ok, err="" if ok else f"HTTP {r.status_code}")
            out.append({"url": u, "status": r.status_code, "reachable": ok})
        except requests.RequestException as e:
            _health(u, False, err=repr(e))
            out.append({"url": u, "status": None, "reachable": False, "error": repr(e)[:200]})
    flush_health()
    return out


def check(do_probe: bool = True) -> dict:
    rows = []
    for sym in all_symbols():
        sp = get_spec(sym); v = sp.verification()
        rows.append({"symbol": sym, "version": sp.version, "fully_verified": v["fully_verified"],
                     "unverified": v["unverified"], "stale": v["stale"], "missing": v["missing"]})
    res = {"instruments": rows, "sources": probe() if do_probe else [],
           "blocked": [r["symbol"] for r in rows if not r["fully_verified"]]}
    audit("btcc_execution", "spec_check", {"blocked": res["blocked"],
                                           "sources_reachable": [s["reachable"] for s in res["sources"]]})
    return res
