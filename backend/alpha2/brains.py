"""Specialist engines. Each turns features into a directional score in [-1, 1] and
lists the evidence behind it. Scores are vectorised, so their predictive value is
measured on history (research.py) and only engines with measured value get weight.
"""
from __future__ import annotations
import numpy as np, pandas as pd


def _t(x):
    return np.tanh(x)


def structure(f):
    pos = (f.close - f.swing_low) / (f.swing_high - f.swing_low).replace(0, np.nan)
    return _t(0.6 * f.structure + 0.4 * np.sign(f.ema50 - f.ema200) + 0.3 * (pos.clip(0, 1) - 0.5))

def liquidity(f):
    up, dn = (f.hh50 - f.close) / f.atr, (f.close - f.ll50) / f.atr        # nearer pool attracts
    swept = (f.low < f.ll20) * (f.close > f.ll20) * 1.0 - (f.high > f.hh20) * (f.close < f.hh20) * 1.0
    return _t((dn - up) / (dn.abs() + up.abs() + 1) + swept)

def orderflow(f):
    return _t(0.6 * f.delta_z.clip(-3, 3) / 2 + 4 * f.cvd20)

def smart_money(f):
    lo = ((f.low <= f.fvg_up_top) & (f.close > f.fvg_up_bot)) * 1.0 + ((f.low <= f.ob_up_top) & (f.close > f.ob_up_bot)) * 1.0
    sh = ((f.high >= f.fvg_dn_bot) & (f.close < f.fvg_dn_top)) * 1.0 + ((f.high >= f.ob_dn_bot) & (f.close < f.ob_dn_top)) * 1.0
    return _t(0.7 * (lo - sh))

def derivatives(f):
    return _t(-0.4 * f.funding_z.clip(-3, 3).fillna(0) - 0.4 * f.crowd_z.clip(-3, 3).fillna(0) + 0.2 * f.top_z.clip(-3, 3).fillna(0)) \
        .where(f.funding.notna())

def quant(f):
    return _t(f.mom30 / (f.atr_pct * np.sqrt(30)) * 0.5 + f.kslope * 5)


SCORERS = {"structure": structure, "liquidity": liquidity, "orderflow": orderflow,
           "smart_money": smart_money, "derivatives": derivatives, "quant": quant}
TITLES = {"structure": "Market Structure", "liquidity": "Liquidity Intelligence", "orderflow": "Order Flow",
          "smart_money": "Smart Money", "derivatives": "Derivatives Intelligence", "quant": "Quantitative Intelligence"}


def scores(f: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({k: fn(f) for k, fn in SCORERS.items()}, index=f.index)


def _n(x, d=2):
    return "n/a" if x is None or not np.isfinite(x) else f"{x:,.{d}f}"


def evidence(r: pd.Series) -> dict[str, list[str]]:
    trend = "above" if r.ema50 > r.ema200 else "below"
    last = {1: "up", -1: "down"}.get(int(r.structure), "none")
    e = {
        "structure": [f"Last structure break: {last}", f"EMA50 {trend} EMA200, ADX {_n(r.adx, 0)}",
                      f"Swing high {_n(r.swing_high)}, swing low {_n(r.swing_low)}"],
        "liquidity": [f"50-bar high {_n(r.hh50)} is {_n((r.hh50 - r.close) / r.atr, 1)} ATR away",
                      f"50-bar low {_n(r.ll50)} is {_n((r.close - r.ll50) / r.atr, 1)} ATR away",
                      "Stops are assumed to sit beyond these extremes; that is an estimate"],
        "orderflow": [f"Taker delta {_n(100 * r.delta_ratio, 1)}% of volume (z {_n(r.delta_z)})", f"20-bar CVD {_n(100 * r.cvd20, 1)}% of volume"],
        "smart_money": [f"Bullish gap {_n(r.fvg_up_bot)} to {_n(r.fvg_up_top)}", f"Bearish gap {_n(r.fvg_dn_bot)} to {_n(r.fvg_dn_top)}",
                        f"Bullish order block {_n(r.ob_up_bot)} to {_n(r.ob_up_top)}", f"Bearish order block {_n(r.ob_dn_bot)} to {_n(r.ob_dn_top)}"],
        "derivatives": [f"Funding {_n(100 * r.funding, 4)}% (z {_n(r.funding_z)})", f"Open interest change z {_n(r.oi_z)}",
                        f"Account long/short ratio z {_n(r.crowd_z)}"],
        "quant": [f"30-bar log return {_n(100 * r.mom30, 2)}%", f"RSI {_n(r.rsi, 0)}, Bollinger z {_n(r.bb_z)}", f"Kalman slope {_n(r.kslope, 3)} ATR per bar"],
    }
    return e
