"""Ingestion, immutable raw storage, provenance and versioned clean datasets."""
from __future__ import annotations
import datetime as dt, hashlib, io, json
from pathlib import Path
import numpy as np
import pandas as pd
from sqlalchemy import select
from ..core.config import RAW_DIR, CLEAN_DIR
from ..core.db import session, Dataset, utcnow, audit
from . import sources as S
from .validation import validate_ohlcv, clean_ohlcv

VALIDATOR_VERSION = "4"  # bump when validation/cleaning logic changes -> new dataset version
KLINE_COLS = ["open_time", "open", "high", "low", "close", "volume", "close_time", "quote_volume",
              "count", "taker_buy_volume", "taker_buy_quote_volume", "ignore"]


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def save_raw(blob: bytes, source: str, instrument: str, data_type: str, resolution: str, name: str) -> Dataset:
    """Write once. If a file with the same name exists it is never overwritten."""
    d = RAW_DIR / source / instrument / data_type / (resolution or "na")
    d.mkdir(parents=True, exist_ok=True)
    path = d / name
    with session() as s:
        existing = s.scalars(select(Dataset).where(Dataset.kind == "raw", Dataset.path == str(path))).first()
        if existing:
            return existing
        if not path.exists():
            path.write_bytes(blob)
            path.chmod(0o444)
        ds = Dataset(kind="raw", source=source, instrument=instrument, data_type=data_type,
                     resolution=resolution, path=str(path), sha256=_sha(path.read_bytes()),
                     validation_status="raw")
        s.add(ds); s.flush()
        return ds


def raw_exists(source, instrument, data_type, resolution, name) -> bool:
    return (RAW_DIR / source / instrument / data_type / (resolution or "na") / name).exists()


def _parse_binance_klines(text: str) -> pd.DataFrame:
    first = text.split("\n", 1)[0]
    df = pd.read_csv(io.StringIO(text), header=0 if first.startswith("open_time") else None)
    df.columns = KLINE_COLS[: len(df.columns)]
    t = df["open_time"].astype("int64")
    t = np.where(t > 10**14, t // 1000, t)  # microseconds -> ms
    out = pd.DataFrame({c: df[c].astype(float) for c in ["open", "high", "low", "close", "volume"]})
    out.index = pd.to_datetime(t, unit="ms"); out.index.name = "ts"
    return out


def _parse_binance_funding(text: str) -> pd.DataFrame:
    first = text.split("\n", 1)[0]
    df = pd.read_csv(io.StringIO(text), header=0 if "calc_time" in first else None)
    df.columns = ["calc_time", "funding_interval_hours", "last_funding_rate"][: len(df.columns)]
    out = pd.DataFrame({"rate": df["last_funding_rate"].astype(float)})
    out.index = pd.to_datetime(df["calc_time"].astype("int64"), unit="ms").dt.floor("min"); out.index.name = "ts"
    return out


def _parse_yahoo(blob: bytes, tf: str, retrieved: dt.datetime) -> pd.DataFrame:
    res = json.loads(blob)["chart"]["result"][0]
    ts = res.get("timestamp") or []
    q = res["indicators"]["quote"][0]
    df = pd.DataFrame({k: q[k] for k in ["open", "high", "low", "close", "volume"]},
                      index=pd.to_datetime(ts, unit="s"))
    df.index.name = "ts"
    df = df.dropna(subset=["open", "high", "low", "close"])
    df["volume"] = df["volume"].fillna(0).astype(float)
    if tf == "1d":
        df.index = df.index.normalize()
        # today's bar is still forming until the cash close (~21:00 UTC)
        df = df[df.index + pd.Timedelta(hours=21) <= pd.Timestamp(retrieved)]
    else:  # drop incomplete (still-forming) bars: prevents incomplete-candle leakage
        df = df[df.index + pd.Timedelta(milliseconds=S.TF_MS[tf]) <= pd.Timestamp(retrieved)]
        et = df.index.tz_localize("UTC").tz_convert("America/New_York")
        df = df[(et.hour * 60 + et.minute) < 16 * 60]   # drop zero-length 16:00 closing prints
    return df


def ingest_crypto(symbol: str, tf: str, log=print) -> int:
    """Download missing monthly + current-month daily archives. Returns new raw files count."""
    n = 0
    for m in S.month_list(S.CRYPTO_START[tf]):
        name = f"{symbol}-{tf}-{m}.zip"
        if raw_exists("binance_vision_um", symbol, "ohlcv", tf, name):
            continue
        blob = S.binance_monthly(symbol, "klines", tf, m)
        if blob:
            save_raw(blob, "binance_vision_um", symbol, "ohlcv", tf, name); n += 1
    today = dt.datetime.now(dt.timezone.utc).date()
    for k in range(1, today.day):
        day = today.replace(day=k).isoformat()
        name = f"{symbol}-{tf}-{day}.zip"
        if raw_exists("binance_vision_um", symbol, "ohlcv_daily", tf, name):
            continue
        blob = S.binance_daily_klines(symbol, tf, day)
        if blob:
            save_raw(blob, "binance_vision_um", symbol, "ohlcv_daily", tf, name); n += 1
    log(f"[data] {symbol} {tf}: {n} new raw files")
    return n


def ingest_funding(symbol: str, log=print) -> int:
    n = 0
    for m in S.month_list(72):
        name = f"{symbol}-fundingRate-{m}.zip"
        if raw_exists("binance_vision_um", symbol, "funding", "", name):
            continue
        blob = S.binance_monthly(symbol, "fundingRate", "", m)
        if blob:
            save_raw(blob, "binance_vision_um", symbol, "funding", "", name); n += 1
    log(f"[data] {symbol} funding: {n} new raw files")
    return n


def ingest_index(symbol: str, tf: str, log=print) -> int:
    retrieved = utcnow()
    blob = S.yahoo_chart(symbol, tf)
    name = f"{symbol}-{tf}-{retrieved:%Y%m%dT%H%M%S}.json"
    save_raw(blob, "yahoo", symbol, "ohlcv", tf, name)
    log(f"[data] {symbol} {tf}: snapshot saved")
    return 1


def _raw_rows(source, instrument, data_type, tf):
    with session() as s:
        q = select(Dataset).where(Dataset.kind == "raw", Dataset.source == source,
                                  Dataset.instrument == instrument, Dataset.data_type.in_(data_type),
                                  Dataset.resolution == tf, Dataset.validation_status != "archived").order_by(Dataset.id)
        return list(s.scalars(q))


def build_clean(instrument: str, tf: str, portfolio: str) -> Dataset | None:
    """Merge raw files -> validate -> clean -> new versioned parquet if content changed."""
    if portfolio == "crypto":
        raws = _raw_rows("binance_vision_um", instrument, ["ohlcv", "ohlcv_daily"], tf)
        frames = [_parse_binance_klines(S.unzip_csv(Path(r.path).read_bytes())) for r in raws]
        source = "binance_vision_um"
    else:
        raws = _raw_rows("yahoo", instrument, ["ohlcv"], tf)
        frames, kept = [], []
        for r in raws:   # validate each immutable snapshot; flag (never delete) wrong-resolution ones
            f = _parse_yahoo(Path(r.path).read_bytes(), tf, r.retrieved_at)
            if r.validation_status == "rejected":
                continue
            rep = validate_ohlcv(f, S.TF_MS[tf], session_aware=True)
            if rep.get("wrong_resolution"):
                with session() as s:
                    x = s.get(Dataset, r.id); x.validation_status = "rejected"
                    x.quality_report = json.dumps({"rejected": "bar spacing does not match resolution", **rep})
                continue
            frames.append(f); kept.append(r)
        raws = kept
        source = "yahoo"
    if not frames:
        return None
    df = pd.concat(frames)
    # later snapshots win for overlapping bars (corrections are logged as overlap revisions)
    df = df[~df.index.duplicated(keep="last")] if portfolio == "index" else df
    pre = validate_ohlcv(df, S.TF_MS[tf], session_aware=portfolio == "index")
    df, clog = clean_ohlcv(df)
    post = validate_ohlcv(df, S.TF_MS[tf], session_aware=portfolio == "index")
    buf = io.BytesIO(); df.to_parquet(buf); blob = buf.getvalue()
    digest = _sha(pd.util.hash_pandas_object(df).values.tobytes() + VALIDATOR_VERSION.encode())
    with session() as s:
        last = s.scalars(select(Dataset).where(Dataset.kind == "clean", Dataset.instrument == instrument,
                                               Dataset.resolution == tf, Dataset.data_type == "ohlcv")
                         .order_by(Dataset.version.desc())).first()
        if last and last.sha256 == digest and last.validation_status != "archived":
            return last          # identical content already materialised locally
        ver = (last.version + 1) if last else 1
        path = CLEAN_DIR / instrument / f"{tf}_v{ver}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(blob)
        ds = Dataset(kind="clean", source=source, instrument=instrument, data_type="ohlcv", resolution=tf,
                     path=str(path), sha256=digest, rows=len(df), start_ts=df.index[0].to_pydatetime(),
                     end_ts=df.index[-1].to_pydatetime(), version=ver,
                     parent_ids=json.dumps([r.id for r in raws]),
                     validation_status=post["status"],
                     quality_report=json.dumps({"pre_clean": pre, "cleaning": clog, "post_clean": post}))
        s.add(ds); s.flush()
    audit("data", "clean_dataset", {"instrument": instrument, "tf": tf, "version": ver, "rows": len(df)})
    return ds


def build_funding(symbol: str) -> Dataset | None:
    raws = _raw_rows("binance_vision_um", symbol, ["funding"], "")
    if not raws:
        return None
    df = pd.concat([_parse_binance_funding(S.unzip_csv(Path(r.path).read_bytes())) for r in raws]).sort_index()
    df = df[~df.index.duplicated(keep="first")]
    digest = _sha(pd.util.hash_pandas_object(df).values.tobytes())
    with session() as s:
        last = s.scalars(select(Dataset).where(Dataset.kind == "clean", Dataset.instrument == symbol,
                                               Dataset.data_type == "funding").order_by(Dataset.version.desc())).first()
        if last and last.sha256 == digest and last.validation_status != "archived":
            return last          # identical content already materialised locally
        ver = (last.version + 1) if last else 1
        path = CLEAN_DIR / symbol / f"funding_v{ver}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True); df.to_parquet(path)
        ds = Dataset(kind="clean", source="binance_vision_um", instrument=symbol, data_type="funding",
                     resolution="8h", path=str(path), sha256=digest, rows=len(df),
                     start_ts=df.index[0].to_pydatetime(), end_ts=df.index[-1].to_pydatetime(), version=ver,
                     parent_ids=json.dumps([r.id for r in raws]), validation_status="pass",
                     quality_report=json.dumps({"rows": len(df), "mean_rate": float(df.rate.mean())}))
        s.add(ds); s.flush()
        return ds


def latest_clean(instrument: str, tf: str, data_type: str = "ohlcv") -> Dataset | None:
    with session() as s:
        # archived records (imported research history) are provenance only: their files are not local
        q = select(Dataset).where(Dataset.kind == "clean", Dataset.instrument == instrument, Dataset.data_type == data_type,
                                  Dataset.validation_status != "archived")
        if data_type == "ohlcv":
            q = q.where(Dataset.resolution == tf)
        return s.scalars(q.order_by(Dataset.version.desc())).first()


def load_clean(ds: Dataset) -> pd.DataFrame:
    return pd.read_parquet(ds.path)
