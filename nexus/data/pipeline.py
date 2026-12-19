"""Full data refresh: ingest -> validate -> clean for every configured market/timeframe."""
from __future__ import annotations
from ..core.db import get_settings
from . import store

INDEX_TFS = ["5m", "15m", "30m", "1h", "1d"]   # 3m/1m unavailable; 4h/12h not meaningful for a 6.5h session


def refresh_all(log=print, crypto_tfs=None) -> dict:
    st = get_settings()
    out = {}
    for sym in st["markets"]["crypto"]:
        try:
            store.ingest_funding(sym, log); store.build_funding(sym)
        except Exception as e:
            log(f"[data] funding {sym} failed: {e}")
        for tf in (crypto_tfs or st["timeframes"]):
            try:
                store.ingest_crypto(sym, tf, log)
                ds = store.build_clean(sym, tf, "crypto")
                out[f"{sym}:{tf}"] = ds.rows if ds else 0
            except Exception as e:
                log(f"[data] {sym} {tf} failed: {e}"); out[f"{sym}:{tf}"] = f"error: {e}"
    for sym in st["markets"]["index"]:
        for tf in INDEX_TFS:
            if tf not in st["timeframes"]:
                continue
            try:
                store.ingest_index(sym, tf, log)
                ds = store.build_clean(sym, tf, "index")
                out[f"{sym}:{tf}"] = ds.rows if ds else 0
            except Exception as e:
                log(f"[data] {sym} {tf} failed: {e}"); out[f"{sym}:{tf}"] = f"error: {e}"
    return out


if __name__ == "__main__":
    import json
    print(json.dumps(refresh_all(), indent=1))
