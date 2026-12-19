"""Market data sources. Each fetch returns raw bytes + metadata; nothing is fabricated.

Why these sources: BTCC's public site/API is not reachable from automated clients in the
build environment, so historical research uses documented PROXY venues:
  * crypto history: Binance USDT-M perpetual bulk archive (data.binance.vision) -
    OHLCV for every required timeframe + actual historical funding rates.
  * index history: Yahoo Finance chart API for ^GSPC / ^NDX cash indices (unofficial endpoint).
  * live/paper: OKX public REST (perpetual best bid/ask, candles, current funding).
The proxy relationship is recorded in provenance; strategies remain unqualified for BTCC
until BTCC specs are verified (see specs).
"""
from __future__ import annotations
import datetime as dt, io, time, zipfile
import requests

UA = {"User-Agent": "Mozilla/5.0 (NEXUS research client)"}
BV = "https://data.binance.vision/data/futures/um"
TF_MS = {"1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
         "1h": 3_600_000, "4h": 14_400_000, "12h": 43_200_000, "1d": 86_400_000}
CRYPTO_START = {"1m": 12, "3m": 18, "5m": 24, "15m": 36, "30m": 36, "1h": 60, "4h": 72, "12h": 72, "1d": 72}  # months back
YAHOO_SYMBOL = {"US500": "^GSPC", "NAS100": "^NDX"}
YAHOO_RANGE = {"5m": "60d", "15m": "60d", "30m": "60d", "1h": "730d", "1d": "10y"}  # "max" returns quarterly bars
OKX_INST = {"BTCUSDT": "BTC-USDT-SWAP", "ETHUSDT": "ETH-USDT-SWAP", "SOLUSDT": "SOL-USDT-SWAP"}
OKX_BAR = {"1m": "1m", "3m": "3m", "5m": "5m", "15m": "15m", "30m": "30m", "1h": "1H", "4h": "4H", "12h": "12Hutc", "1d": "1Dutc"}


_HEALTH_BUF: dict = {}
_HEALTH_LOCK = __import__("threading").Lock()


def _health(url: str, ok: bool, latency_ms: float | None = None, err: str = ""):
    """Buffer per-host source health in memory. Never touches the database here: callers may be inside
    an open write transaction, and a nested write would wait on its own lock. flush_health() persists."""
    from urllib.parse import urlparse
    import datetime as _dt
    host = urlparse(url).netloc
    now = _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)
    with _HEALTH_LOCK:
        h = _HEALTH_BUF.setdefault(host, {"ok": 0, "fail": 0, "reset": False, "tail_fail": 0, "last_ok": None,
                                          "last_failure": None, "err": "", "lat": None})
        if ok:
            h["ok"] += 1; h["reset"] = True; h["tail_fail"] = 0; h["last_ok"] = now; h["lat"] = latency_ms
        else:
            h["fail"] += 1; h["tail_fail"] += 1; h["last_failure"] = now; h["err"] = err[:500]


def flush_health() -> int:
    """Persist buffered source health (call outside any open session). Never raises."""
    with _HEALTH_LOCK:
        buf = dict(_HEALTH_BUF); _HEALTH_BUF.clear()
    if not buf:
        return 0
    try:
        from ..core.db import session, SourceHealth
        with session() as s:
            for host, b in buf.items():
                h = s.get(SourceHealth, host)
                if h is None:
                    h = SourceHealth(host=host, ok_count=0, fail_count=0, consecutive_failures=0, last_error="")
                    s.add(h)
                h.ok_count = (h.ok_count or 0) + b["ok"]; h.fail_count = (h.fail_count or 0) + b["fail"]
                h.consecutive_failures = b["tail_fail"] if b["reset"] else (h.consecutive_failures or 0) + b["tail_fail"]
                if b["last_ok"]:
                    h.last_ok = b["last_ok"]; h.last_latency_ms = b["lat"]
                if b["last_failure"]:
                    h.last_failure = b["last_failure"]; h.last_error = b["err"]
        return len(buf)
    except Exception:
        return 0


def _get(url: str, params=None, timeout=30, retries=3) -> requests.Response | None:
    """GET with retries, exponential backoff and 429 rate-limit handling (honours Retry-After)."""
    last = ""
    for i in range(retries):
        t0 = time.time()
        try:
            r = requests.get(url, params=params, headers=UA, timeout=timeout)
            if r.status_code == 404:
                _health(url, True, (time.time() - t0) * 1000); return None
            if r.status_code == 429:
                last = "HTTP 429 rate limited"
                wait = float(r.headers.get("Retry-After", 5 * (i + 1)) or 5)
                time.sleep(min(wait, 60)); continue
            r.raise_for_status()
            _health(url, True, (time.time() - t0) * 1000)
            return r
        except requests.RequestException as e:
            last = repr(e)
            if i == retries - 1:
                _health(url, False, err=last); raise
            time.sleep(2 ** (i + 1))
    _health(url, False, err=last)
    raise requests.RequestException(f"giving up after {retries} attempts: {last}")


def month_list(months_back: int, today: dt.date | None = None) -> list[str]:
    today = today or dt.datetime.now(dt.timezone.utc).date()
    y, m = today.year, today.month
    out = []
    for _ in range(months_back):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        out.append(f"{y:04d}-{m:02d}")
    return sorted(out)


def binance_monthly(symbol: str, kind: str, tf: str, month: str) -> bytes | None:
    """kind: klines | fundingRate. Returns the raw zip bytes or None if not published."""
    if kind == "klines":
        url = f"{BV}/monthly/klines/{symbol}/{tf}/{symbol}-{tf}-{month}.zip"
    else:
        url = f"{BV}/monthly/fundingRate/{symbol}/{symbol}-fundingRate-{month}.zip"
    r = _get(url)
    return r.content if r is not None else None


def binance_daily_klines(symbol: str, tf: str, day: str) -> bytes | None:
    r = _get(f"{BV}/daily/klines/{symbol}/{tf}/{symbol}-{tf}-{day}.zip")
    return r.content if r is not None else None


def unzip_csv(blob: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        return z.read(z.namelist()[0]).decode()


def yahoo_chart(symbol: str, tf: str) -> bytes:
    sym = YAHOO_SYMBOL[symbol]
    interval = {"1h": "60m"}.get(tf, tf)
    r = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}",
             params={"interval": interval, "range": YAHOO_RANGE[tf], "includePrePost": "false"})
    if r is None:
        raise RuntimeError(f"yahoo returned 404 for {sym}")
    return r.content


def okx_ticker(symbol: str) -> dict:
    r = _get("https://www.okx.com/api/v5/market/ticker", params={"instId": OKX_INST[symbol]}, timeout=10)
    d = r.json()["data"][0]
    return {"bid": float(d["bidPx"]), "ask": float(d["askPx"]), "last": float(d["last"]),
            "bid_sz": float(d["bidSz"]), "ask_sz": float(d["askSz"]), "ts_ms": int(d["ts"])}


def okx_funding(symbol: str) -> float | None:
    r = _get("https://www.okx.com/api/v5/public/funding-rate", params={"instId": OKX_INST[symbol]}, timeout=10)
    try:
        return float(r.json()["data"][0]["fundingRate"])
    except Exception:
        return None


def okx_candles(symbol: str, tf: str, limit: int = 300) -> list[list]:
    """Returns only CONFIRMED (closed) candles, oldest first: [ts_ms, o, h, l, c, vol]."""
    r = _get("https://www.okx.com/api/v5/market/candles",
             params={"instId": OKX_INST[symbol], "bar": OKX_BAR[tf], "limit": min(limit, 300)}, timeout=10)
    rows = [x for x in r.json()["data"] if x[8] == "1"]   # confirm flag
    return [[int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[5])] for x in reversed(rows)]


def yahoo_quote(symbol: str) -> dict:
    """Index level (no bid/ask available from this source)."""
    r = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{YAHOO_SYMBOL[symbol]}",
             params={"interval": "5m", "range": "1d"}, timeout=10)
    meta = r.json()["chart"]["result"][0]["meta"]
    return {"last": float(meta["regularMarketPrice"]), "ts": int(meta["regularMarketTime"])}


OKX_CTVAL = {"BTCUSDT": 0.01, "ETHUSDT": 0.1, "SOLUSDT": 1.0}   # OKX contract value (base units per contract)


def okx_book(symbol: str, depth: int = 20) -> dict:
    """Real order book (top `depth` levels). Sizes converted from OKX contracts to base units."""
    r = _get("https://www.okx.com/api/v5/market/books", params={"instId": OKX_INST[symbol], "sz": depth}, timeout=10)
    d = r.json()["data"][0]; cv = OKX_CTVAL[symbol]
    return {"bids": [(float(x[0]), float(x[1]) * cv) for x in d["bids"]],
            "asks": [(float(x[0]), float(x[1]) * cv) for x in d["asks"]], "ts_ms": int(d["ts"])}


def okx_candles_deep(symbol: str, tf: str, n: int = 1000) -> list[list]:
    """Up to n most recent CONFIRMED candles (oldest first), paginating the history endpoint."""
    rows = okx_candles(symbol, tf, 300)
    while len(rows) < n and rows:
        r = _get("https://www.okx.com/api/v5/market/history-candles",
                 params={"instId": OKX_INST[symbol], "bar": OKX_BAR[tf], "after": rows[0][0], "limit": 100}, timeout=10)
        data = r.json().get("data", []) if r is not None else []
        if not data:
            break
        older = [[int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[5])] for x in reversed(data) if x[8] == "1"]
        rows = older + rows
        time.sleep(0.15)
    return rows[-n:]


def okx_funding_history(symbol: str) -> dict[int, float]:
    """Settled funding rates of the last ~100 settlements: {settlement_ts_ms: realized_rate}."""
    r = _get("https://www.okx.com/api/v5/public/funding-rate-history", params={"instId": OKX_INST[symbol], "limit": 100}, timeout=10)
    out = {}
    for x in (r.json().get("data", []) if r is not None else []):
        try:
            out[int(x["fundingTime"])] = float(x.get("realizedRate") or x["fundingRate"])
        except (KeyError, ValueError):
            pass
    return out
