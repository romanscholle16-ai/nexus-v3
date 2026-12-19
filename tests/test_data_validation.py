import numpy as np, pandas as pd
from conftest import random_walk
from nexus.data.validation import validate_ohlcv, clean_ohlcv

H = 3_600_000


def test_clean_data_passes():
    assert validate_ohlcv(random_walk(500), H)["status"] == "pass"


def test_detects_corruptions():
    df = random_walk(500)
    bad = pd.concat([df, df.iloc[[10]]]).sort_index()            # duplicate
    bad.iloc[20, bad.columns.get_loc("high")] = bad.iloc[20]["low"] * 0.5  # invalid OHLC
    bad.iloc[30, bad.columns.get_loc("close")] = -1                 # impossible price
    bad.iloc[40, bad.columns.get_loc("volume")] = -5                # invalid volume
    bad = bad.drop(bad.index[100:105])                              # gap
    r = validate_ohlcv(bad, H)
    assert r["duplicates"] == 1 and r["invalid_ohlc"] >= 1 and r["nonpositive_price"] >= 1
    assert r["negative_volume"] == 1 and r["gaps"] == 1 and r["missing_bars"] == 5 and r["status"] == "warn"


def test_misaligned_timestamp():
    df = random_walk(100); df.index = df.index + pd.Timedelta(minutes=7)
    assert validate_ohlcv(df, H)["misaligned_ts"] == 100


def test_cleaning_never_invents_bars():
    df = random_walk(300).drop(random_walk(300).index[50:60])
    df.iloc[5, df.columns.get_loc("low")] = df.iloc[5]["high"] * 2
    out, log = clean_ohlcv(df)
    assert len(out) == len(df) - 1 and log["dropped_invalid"] == 1
    assert validate_ohlcv(out, H)["missing_bars"] == 11   # 10-bar gap + dropped invalid bar, never filled
