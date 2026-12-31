"""Data-quality checks for history and for the live feed."""
from __future__ import annotations
import numpy as np, pandas as pd


def audit_bars(b5: pd.DataFrame) -> dict:
    step = pd.Timedelta("5min")
    full = pd.date_range(b5.index[0], b5.index[-1], freq=step)
    gaps = b5.index.to_series().diff()
    bad = (b5.high < b5[["open", "close"]].max(axis=1)) | (b5.low > b5[["open", "close"]].min(axis=1)) | (b5.low <= 0)
    return {"start": str(b5.index[0]), "end": str(b5.index[-1]), "bars": len(b5), "missing_bars": len(full) - len(b5),
            "gaps": int((gaps > step).sum()), "longest_gap_min": float(gaps.max().total_seconds() / 60),
            "duplicates": int(b5.index.duplicated().sum()), "bad_ohlc": int(bad.sum()),
            "zero_volume_bars": int((b5.volume <= 0).sum()),
            "taker_exceeds_volume": int((b5.taker_buy_volume > b5.volume * 1.0001).sum()),
            "nan_cells": int(b5.isna().sum().sum())}


def check_live_bar(prev: pd.Series | None, ts: pd.Timestamp, bar: dict) -> list[str]:
    """Reasons to refuse a bar. An empty list means it is accepted."""
    p = []
    vals = [bar[k] for k in ("open", "high", "low", "close", "volume")]
    if not all(np.isfinite(vals)) or min(vals[:4]) <= 0:
        return ["non-finite or non-positive price"]
    if bar["high"] < max(bar["open"], bar["close"]) or bar["low"] > min(bar["open"], bar["close"]):
        p.append("inconsistent OHLC")
    if bar["volume"] < 0 or bar["taker_buy_volume"] > bar["volume"] * 1.0001:
        p.append("inconsistent volume")
    if prev is not None:
        if ts - prev.name != pd.Timedelta("5min"):
            p.append(f"gap: expected {prev.name + pd.Timedelta('5min')}, got {ts}")
        if abs(bar["open"] / prev.close - 1) > 0.05:
            p.append("open is more than 5% from the previous close")
    return p
