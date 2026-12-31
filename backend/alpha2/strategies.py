"""Signal functions: each returns +1 / -1 / 0 per closed bar. Exits are shared and fixed.

The parameter grid is deliberately small; every entry counts as a trial in the
deflated Sharpe ratio.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import numpy as np, pandas as pd
from .config import Exit, TREND, REVERT
from .features import crossed


def _sig(long, short, idx):
    l, s = np.asarray(long, bool), np.asarray(short, bool)
    return pd.Series(np.where(l & ~s, 1, np.where(s & ~l, -1, 0)).astype(np.int8), index=idx)


def donchian(f, n):
    return _sig(crossed(f.close > f[f"hh{n}"]), crossed(f.close < f[f"ll{n}"]), f.index)

def tsmom(f, n):
    m = f[f"mom{n}"] / (f.atr_pct * np.sqrt(n))
    return _sig(crossed(m > 0.5), crossed(m < -0.5), f.index)

def bos_continuation(f, adx):
    ok = f.adx > adx
    return _sig((f.bos == 1) & (f.structure.shift(1) == 1) & ok, (f.bos == -1) & (f.structure.shift(1) == -1) & ok, f.index)

def choch_reversal(f, vz):
    ok = f.vol_z > vz
    return _sig((f.choch == 1) & ok, (f.choch == -1) & ok, f.index)

def fvg_retest(f, trend):
    lt = (f.ema50 > f.ema200) if trend else True
    st = (f.ema50 < f.ema200) if trend else True
    lo = (f.fvg_new != 1) & (f.low <= f.fvg_up_top) & (f.close > f.fvg_up_bot) & (f.close > f.open) & lt
    sh = (f.fvg_new != -1) & (f.high >= f.fvg_dn_bot) & (f.close < f.fvg_dn_top) & (f.close < f.open) & st
    return _sig(crossed(lo), crossed(sh), f.index)

def order_block(f, trend):
    lt = (f.ema50 > f.ema200) if trend else True
    st = (f.ema50 < f.ema200) if trend else True
    lo = (f.ob_new != 1) & (f.low <= f.ob_up_top) & (f.close > f.ob_up_bot) & (f.close > f.open) & lt
    sh = (f.ob_new != -1) & (f.high >= f.ob_dn_bot) & (f.close < f.ob_dn_top) & (f.close < f.open) & st
    return _sig(crossed(lo), crossed(sh), f.index)

def liquidity_sweep(f, n):
    return _sig((f.low < f[f"ll{n}"]) & (f.close > f[f"ll{n}"]) & (f.vol_z > 0.5),
                (f.high > f[f"hh{n}"]) & (f.close < f[f"hh{n}"]) & (f.vol_z > 0.5), f.index)

def bollinger_reversion(f, z):
    q = f.adx < 25
    return _sig(crossed(f.bb_z < -z) & q, crossed(f.bb_z > z) & q, f.index)

def vwap_reversion(f, k):
    q = f.adx < 25
    return _sig(crossed(f.vwap_dev < -k) & q, crossed(f.vwap_dev > k) & q, f.index)

def squeeze_breakout(f, q):
    was = f.width_rank.shift(1).rolling(5).min() < q
    return _sig(crossed(f.close > f.hh20) & was, crossed(f.close < f.ll20) & was, f.index)

def cvd_divergence(f, z):
    c20 = (f.cvd20 - f.cvd20.rolling(100).mean()) / f.cvd20.rolling(100).std()
    return _sig(crossed((f.close <= f.ll20 * 1.002) & (c20 > z)), crossed((f.close >= f.hh20 * 0.998) & (c20 < -z)), f.index)

def absorption(f, z):
    rng = (f.high - f.low).replace(0, np.nan)
    pos = (f.close - f.low) / rng
    return _sig((f.delta_z < -z) & (pos > 0.6) & (f.vol_z > 0.5), (f.delta_z > z) & (pos < 0.4) & (f.vol_z > 0.5), f.index)

def funding_fade(f, z):
    return _sig(crossed((f.funding_z < -z) & (f.funding < 0)), crossed((f.funding_z > z) & (f.funding > 1e-4)), f.index)

def oi_flush(f, z):
    return _sig(crossed((f.oi_z < -z) & (f.close < f.close.shift(6))), crossed((f.oi_z < -z) & (f.close > f.close.shift(6))), f.index)

def crowd_fade(f, z):
    return _sig(crossed(f.crowd_z < -z), crossed(f.crowd_z > z), f.index)

def trend_pullback(f, adx):
    ok = f.adx > adx
    return _sig((f.ema20 > f.ema50) & (f.ema50 > f.ema200) & (f.low < f.ema20) & (f.close > f.ema20) & (f.close > f.open) & ok,
                (f.ema20 < f.ema50) & (f.ema50 < f.ema200) & (f.high > f.ema20) & (f.close < f.ema20) & (f.close < f.open) & ok, f.index)

def kalman_trend(f, k):
    return _sig(crossed(f.kslope > k), crossed(f.kslope < -k), f.index)

def session_orb(f, hour):
    """First hour after `hour` UTC sets the range; first close outside it trades (15m bars)."""
    hrs = f.index.hour
    day = f.index.normalize()
    inr = pd.Series(hrs == hour, index=f.index)
    hi = f.high.where(inr).groupby(day).cummax().groupby(day).ffill()
    lo = f.low.where(inr).groupby(day).cummin().groupby(day).ffill()
    act = (hrs > hour) & (hrs <= hour + 6)
    up, dn = (f.close > hi) & act, (f.close < lo) & act
    any_before = (up | dn).groupby(day).cumsum().shift(1).fillna(0)
    first = (up | dn).groupby(day).cumsum() == 1
    return _sig(up & first & crossed(up | dn), dn & first & crossed(up | dn), f.index)

def random_entry(f, seed):
    """Control: same exits and costs, no information."""
    h = (f.index.astype("int64").to_numpy() // 10**6 // 60 + seed * 7919).astype(np.uint64)
    h = (h * np.uint64(0x9E3779B97F4A7C15)) >> np.uint64(40)
    return _sig(h % 80 == 0, h % 80 == 1, f.index)


@dataclass(frozen=True)
class Family:
    name: str
    category: str
    fn: object
    params: tuple
    tfs: tuple
    exit: Exit
    note: str = ""


FAMILIES = [
    Family("donchian_breakout", "Trend following", donchian, (20, 50), ("1h", "4h"), TREND, "Close beyond the N-bar range"),
    Family("ts_momentum", "Momentum", tsmom, (30, 90), ("1h", "4h"), TREND, "Volatility-scaled past return"),
    Family("bos_continuation", "Market structure", bos_continuation, (15, 25), ("1h", "4h"), TREND, "Break of structure with trend"),
    Family("choch_reversal", "Market structure", choch_reversal, (0.0, 1.0), ("1h", "4h"), TREND, "Change of character on volume"),
    Family("fvg_retest", "Smart money", fvg_retest, (False, True), ("1h", "4h"), TREND, "Return into a fair value gap"),
    Family("order_block", "Smart money", order_block, (False, True), ("1h", "4h"), TREND, "Return into an order block"),
    Family("liquidity_sweep", "Smart money", liquidity_sweep, (20, 50), ("15m", "1h", "4h"), REVERT, "Wick through a range extreme that closes back inside"),
    Family("bollinger_reversion", "Mean reversion", bollinger_reversion, (2.0, 2.5), ("1h", "4h"), REVERT, "Band stretch in a weak trend"),
    Family("vwap_reversion", "Institutional reference", vwap_reversion, (2.0, 3.0), ("15m", "1h"), REVERT, "Stretch from one-day VWAP"),
    Family("squeeze_breakout", "Volatility", squeeze_breakout, (0.1, 0.2), ("1h", "4h"), TREND, "Breakout after compression"),
    Family("cvd_divergence", "Order flow", cvd_divergence, (0.5, 1.0), ("1h", "4h"), REVERT, "Price extreme without matching delta"),
    Family("absorption", "Order flow", absorption, (1.5, 2.0), ("15m", "1h", "4h"), REVERT, "Aggressive flow that fails to move price"),
    Family("funding_fade", "Derivatives", funding_fade, (1.5, 2.5), ("1h", "4h"), REVERT, "Fade extreme funding"),
    Family("oi_flush", "Derivatives", oi_flush, (2.0, 3.0), ("1h", "4h"), REVERT, "Fade a move that closed open interest"),
    Family("crowd_fade", "Derivatives", crowd_fade, (2.0, 2.5), ("1h", "4h"), REVERT, "Fade the account long/short ratio"),
    Family("trend_pullback", "Trend following", trend_pullback, (15, 25), ("1h", "4h"), TREND, "Pullback to EMA20 in an aligned trend"),
    Family("kalman_trend", "Mathematical", kalman_trend, (0.02, 0.05), ("1h", "4h"), TREND, "Kalman-filtered slope"),
    Family("session_orb", "Institutional reference", session_orb, (0, 13), ("15m",), TREND, "Opening range, 00 or 13 UTC"),
    Family("random_entry", "Control", random_entry, (1, 2), ("1h",), TREND, "Benchmark only, never tradable"),
]
BY_NAME = {f.name: f for f in FAMILIES}
