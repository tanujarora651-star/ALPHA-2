"""Rule-based market regime. Deterministic, causal, one label per closed bar."""
from __future__ import annotations
import numpy as np, pandas as pd

LABELS = ["abnormal", "vol_expansion", "strong_bull", "strong_bear", "weak_bull", "weak_bear", "compression", "range"]
TREND_SET = {"strong_bull", "strong_bear", "weak_bull", "weak_bear"}


def classify(f: pd.DataFrame) -> pd.Series:
    shock = (f.ret.abs() / f.atr_pct.shift(1)) > 4
    bull = (f.close > f.ema50) & (f.ema50 > f.ema200)
    bear = (f.close < f.ema50) & (f.ema50 < f.ema200)
    conds = [shock, (f.vol_rank > 0.95) & (f.vol_z > 1),
             bull & (f.adx > 25), bear & (f.adx > 25), bull & (f.adx > 15), bear & (f.adx > 15), f.width_rank < 0.15]
    r = pd.Series(np.select([c.fillna(False).to_numpy() for c in conds], LABELS[:-1], default="range"), index=f.index)
    return r.where(f.ema200.notna() & f.vol_rank.notna(), "unknown")
