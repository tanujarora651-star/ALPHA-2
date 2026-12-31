"""Setup rules on 1-minute data. Row t uses only bars that had closed at t.

Pre-registered: the families, parameters, exits and gates below were committed before any
backtest of them ran. Gaps (FVG), sweeps and order flow are hypotheses under test, not facts."""
from __future__ import annotations
import hashlib, inspect, sys
from dataclasses import dataclass, asdict
import numpy as np, pandas as pd
from ..config import Costs
from ..features import ema, zscore

COLS = ["open", "high", "low", "close", "volume", "quote_volume", "taker_buy_volume"]
MIN = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "1h": 60, "4h": 240}
TFS = {"SCALP": ("1m", "3m", "5m"), "INTRADAY": ("5m", "15m")}
TPS = {"SCALP": (1.0, 2.0, 3.0), "INTRADAY": (1.5, 3.0, 4.5)}
HOLD = {("SCALP", "1m"): 30, ("SCALP", "3m"): 60, ("SCALP", "5m"): 90, ("INTRADAY", "5m"): 240, ("INTRADAY", "15m"): 480}   # minutes
EXPIRY = {"1m": 2, "3m": 3, "5m": 5, "15m": 10}      # minutes a setup may wait for its entry zone
FUNDING_8H = 1e-4                                    # assumed cost when planning; the backtest charges the real rate
MAX_COST_R, MIN_NET_RR = 0.35, 1.2                   # costs as a share of risk, and net reward to risk at target 2
STOP_ATR = (1.0, 3.0)                                # the stop is structural, kept inside this range
FAMILIES = {                                         # name -> (parameters, what it assumes)
    "sweep_reclaim": ((20, 60), "Price runs the stops beyond a recent extreme, then closes back inside"),
    "trend_pullback": ((0.0, 0.5), "In an hourly trend, price dips through its 20-candle average and closes back"),
    "breakout": ((20, 60), "Price closes beyond a recent range on high volume"),
    "vwap_reclaim": ((0.0, 1.0), "Price crosses back over the session VWAP in the direction of the hourly trend"),
    "flow_imbalance": ((2.0, 3.0), "Unusually one-sided market orders continue in the same direction"),
    "fvg_retest": ((0.25, 0.5), "Price returns to a three-candle gap and holds it"),
}
BASELINES = {"random_entry": ((0,), "Control: random direction at random times"),
             "simple_momentum": ((20,), "Control: follow the sign of the last 20 candles")}


@dataclass(frozen=True)
class ForwardGates:
    """Needed on top of config.Gates. Only trades recorded live, before their outcome existed, count.
    A count, not a number of days: quiet weeks prove nothing."""
    min_trades: int = 100
    min_days: int = 20              # distinct days with a trade, so one wild day cannot decide
    min_mean_r_lower95: float = 0.0


def resample(m1: pd.DataFrame, tf: str) -> pd.DataFrame:
    """Candles from real 1-minute bars. A candle missing any minute is dropped, never filled."""
    n = MIN[tf]
    if n == 1:
        return m1[COLS].copy()
    g = m1[COLS].resample(f"{n}min", label="left", closed="left")
    out = g.agg({k: v for k, v in zip(COLS, ("first", "max", "min", "last", "sum", "sum", "sum"))})
    return out[g.size() == n]


def trend(m1: pd.DataFrame, tf: str) -> pd.DataFrame:
    f = resample(m1, tf)
    e20, e50 = ema(f.close, 20), ema(f.close, 50)
    t = np.where((e20 > e50) & (f.close > e50), 1.0, np.where((e20 < e50) & (f.close < e50), -1.0, 0.0))
    return pd.DataFrame({"close_ts": f.index + pd.Timedelta(minutes=MIN[tf]), "t": np.where(e50.notna(), t, np.nan)})


def build(m1: pd.DataFrame, tf: str, ctx: dict | None = None) -> pd.DataFrame:
    f = resample(m1, tf)
    o, h, l, c, v = f.open, f.high, f.low, f.close, f.volume
    f["close_ts"] = f.index + pd.Timedelta(minutes=MIN[tf])
    pc = c.shift(1)
    f["atr"] = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    f["atr_pct"] = f.atr / c
    f["vol_rank"] = f.atr_pct.rolling(250).rank(pct=True)
    f["shock"] = (c - pc).abs() / f.atr.shift(1)
    f["ema20"], f["ema50"] = ema(c, 20), ema(c, 50)
    f["delta_ratio"] = (2 * f.taker_buy_volume - v) / v.replace(0, np.nan)
    f["delta_z"], f["vol_z"] = zscore(f.delta_ratio, 50), zscore(np.log(v.replace(0, np.nan)), 50)
    for n in (20, 60):
        f[f"hh{n}"], f[f"ll{n}"] = h.rolling(n).max().shift(1), l.rolling(n).min().shift(1)
    f["low3"], f["high3"] = l.rolling(3).min(), h.rolling(3).max()
    f["mom20"] = c / c.shift(20) - 1
    # session VWAP restarts at 00:00 UTC, from 1-minute bars
    day = m1.index.floor("D")
    q, w = m1.quote_volume.groupby(day).cumsum(), m1.volume.groupby(day).cumsum()
    f["svwap"] = (q / w.replace(0, np.nan)).reindex(f.index + pd.Timedelta(minutes=MIN[tf] - 1)).to_numpy()
    f["session_min"] = (f.index - f.index.floor("D")).total_seconds() / 60 + MIN[tf]
    gu, gd = l - h.shift(2), l.shift(2) - h
    for k, g, a, b in (("up", gu, h.shift(2), l), ("dn", gd, h, l.shift(2))):
        new = g > 0.25 * f.atr
        f[f"gap_{k}_bot"], f[f"gap_{k}_top"] = a.where(new).ffill(limit=30), b.where(new).ffill(limit=30)
        f[f"gap_{k}_size"] = (g / f.atr).where(new).ffill(limit=30)
    # hourly and 4-hour trend, joined on candles that had already closed
    key = pd.DataFrame({"close_ts": f.close_ts.to_numpy()})
    for t in ("1h", "4h"):
        x = (ctx or {}).get(t)
        x = trend(m1, t) if x is None else x
        x = x.assign(close_ts=x.close_ts.astype(key.close_ts.dtype))
        f[f"t{t}"] = pd.merge_asof(key, x, on="close_ts", tolerance=pd.Timedelta(minutes=2 * MIN[t])).t.to_numpy() if len(x) else np.nan
    return f


def filters(f: pd.DataFrame) -> pd.DataFrame:
    """Conditions every setup needs, whatever its family."""
    return pd.DataFrame({"warm": f.atr.gt(0) & f.vol_rank.notna() & f.t1h.notna() & f.t4h.notna(),
                         "volatility": f.vol_rank.between(0.05, 0.97), "no_shock": f.shock < 4, "volume": f.volume > 0})


def signals(f: pd.DataFrame, fam: str, p) -> pd.DataFrame:
    """side (+1, -1, 0) and the structural level that would prove the idea wrong."""
    c, a = f.close, f.atr
    cross = lambda x: x & ~x.shift(1, fill_value=False)
    if fam == "sweep_reclaim":
        mid = (f.high + f.low) / 2
        up = (f.low < f[f"ll{p}"]) & (c > f[f"ll{p}"]) & (c > mid) & (f.delta_ratio > 0) & (f.t4h >= 0)
        dn = (f.high > f[f"hh{p}"]) & (c < f[f"hh{p}"]) & (c < mid) & (f.delta_ratio < 0) & (f.t4h <= 0)
        lu, ld = f.low - 0.1 * a, f.high + 0.1 * a
    elif fam == "trend_pullback":
        up = (f.t1h > 0) & (f.t4h >= 0) & (f.ema20 > f.ema50) & (f.low <= f.ema20) & (c > f.ema20) & (c > f.open) & (f.delta_z > p)
        dn = (f.t1h < 0) & (f.t4h <= 0) & (f.ema20 < f.ema50) & (f.high >= f.ema20) & (c < f.ema20) & (c < f.open) & (f.delta_z < -p)
        lu, ld = f.low3 - 0.1 * a, f.high3 + 0.1 * a
    elif fam == "breakout":
        up, dn = cross(c > f[f"hh{p}"]) & (f.vol_z > 1) & (f.t1h >= 0), cross(c < f[f"ll{p}"]) & (f.vol_z > 1) & (f.t1h <= 0)
        lu, ld = f[f"hh{p}"] - 0.5 * a, f[f"ll{p}"] + 0.5 * a
    elif fam == "vwap_reclaim":
        ok = f.session_min > 60
        up, dn = cross(c > f.svwap) & (f.t1h > 0) & (f.delta_z > p) & ok, cross(c < f.svwap) & (f.t1h < 0) & (f.delta_z < -p) & ok
        lu, ld = f.low3 - 0.1 * a, f.high3 + 0.1 * a
    elif fam == "flow_imbalance":
        up, dn = cross(f.delta_z > p) & (f.vol_z > 1) & (c > f.open) & (f.t1h >= 0), cross(f.delta_z < -p) & (f.vol_z > 1) & (c < f.open) & (f.t1h <= 0)
        lu, ld = c - 1.5 * a, c + 1.5 * a
    elif fam == "fvg_retest":
        up = (f.gap_up_size >= p) & (f.low <= f.gap_up_top) & (c > f.gap_up_top) & (f.low.shift(1) > f.gap_up_top.shift(1)) & (f.gap_up_top == f.gap_up_top.shift(1)) & (f.t1h > 0)
        dn = (f.gap_dn_size >= p) & (f.high >= f.gap_dn_bot) & (c < f.gap_dn_bot) & (f.high.shift(1) < f.gap_dn_bot.shift(1)) & (f.gap_dn_bot == f.gap_dn_bot.shift(1)) & (f.t1h < 0)
        lu, ld = f.gap_up_bot - 0.1 * a, f.gap_dn_top + 0.1 * a
    elif fam == "simple_momentum":
        up, dn = cross(f.mom20 > 0), cross(f.mom20 < 0)
        lu, ld = c - 1.5 * a, c + 1.5 * a
    elif fam == "random_entry":                      # a fixed hash of the time, so every run draws the same trades
        z = (f.index.as_unit("s").asi8.astype(np.uint64) // np.uint64(60) * np.uint64(0x9E3779B97F4A7C15)) >> np.uint64(40)
        r = pd.Series(z.astype(float) / 2 ** 24, index=f.index)
        up, dn = r < 0.01, r > 0.99
        lu, ld = c - 1.5 * a, c + 1.5 * a
    else:
        raise KeyError(fam)
    ok = filters(f).all(axis=1)
    side = np.where(up & ok, 1, np.where(dn & ok, -1, 0))
    return pd.DataFrame({"side": side, "level": np.where(side > 0, lu, np.where(side < 0, ld, np.nan))}, index=f.index)


def stop_distance(ref, level, atr):
    return np.clip(np.abs(ref - level), STOP_ATR[0] * atr, STOP_ATR[1] * atr)


def cost_r(ref, dist, hold_min, costs=Costs(), funding=FUNDING_8H):
    """Entry and exit fees and slippage plus expected funding, in units of the risk."""
    return (2 * (costs.taker + costs.slippage) + funding * hold_min / 480) * ref / dist


def net_rr(tp_r, cr):
    """Reward to risk after costs: what is won at the target against what is lost at the stop."""
    return (tp_r - cr) / (1 + cr)


def eligible(cr, tps):
    return (cr <= MAX_COST_R) & (net_rr(tps[1], cr) >= MIN_NET_RR)


def plan(ref: float, side: int, level: float, atr: float, mode: str, tf: str, costs=Costs()) -> dict:
    """Absolute prices, fixed at the moment the candle closes."""
    d = float(stop_distance(ref, level, atr))
    hold, cr = HOLD[mode, tf], float(cost_r(ref, d, HOLD[mode, tf], costs))
    z = sorted((ref - side * 0.30 * d, ref + side * 0.15 * d))
    return {"ref": ref, "side": side, "zone": z, "stop": ref - side * d, "tps": [ref + side * r * d for r in TPS[mode]], "tps_r": list(TPS[mode]), "risk": d, "risk_pct": d / ref,
            "cost_r": cr, "net_rr": [float(net_rr(r, cr)) for r in TPS[mode]], "hold_min": hold, "expiry_min": EXPIRY[tf], "eligible": bool(eligible(cr, TPS[mode]))}


def play(o, h, l, c, i, n, p, delay=0):
    """Follow one plan over 1-minute bars i..n-1, bar i being the first after the signal. Shared by the
    backtest and the live journal, which simply calls it again on every new minute.

    Entry: the first open inside the zone, else MISSED. If a stop and a target share a bar the stop is
    first. A target needs a trade beyond it, not a touch. After target 1 the stop moves to the entry."""
    s, (zl, zh) = p["side"], p["zone"]
    j, last = i + delay, i + delay + p["expiry_min"]
    while j < min(n, last) and not zl <= o[j] <= zh:
        j += 1
    if j >= last:
        return {"status": "MISSED"}
    if j >= n:
        return {"status": "WAITING"}
    entry, stop, tps, left, hit, fills = o[j], p["stop"], p["tps"], 1.0, 0, []
    risk, end, worst, k = abs(entry - stop), j + p["hold_min"], entry, j
    while k < n:
        adverse, favour = (l[k], h[k]) if s > 0 else (h[k], l[k])
        if (adverse - worst) * s < 0:
            worst = adverse
        if (adverse - stop) * s <= 0:
            fills.append(("breakeven" if hit else "stop", o[k] if (o[k] - stop) * s < 0 else stop, left))
            left = 0.0
        while left and hit < 3 and (favour - tps[hit]) * s > 0:
            q = left if hit == 2 else 1 / 3
            fills.append((f"tp{hit + 1}", tps[hit], q))
            hit += 1
            left = 0.0 if hit == 3 else left - q
        if left and k + 1 >= end:
            fills.append(("time", c[k], left))
            left = 0.0
        if not left:
            break
        if hit:
            stop = max(stop, entry) if s > 0 else min(stop, entry)
        k += 1
    gross = sum(s * (px - entry) * q for _, px, q in fills)
    out = sum(px * q for _, px, q in fills)
    return {"status": "OPEN" if left else "CLOSED", "entry_i": j, "exit_i": min(k, n - 1), "entry": entry, "stop": stop, "hit": hit, "left": left, "fills": fills,
            "risk": risk, "gross_r": gross / risk, "exit_notional": out, "mae_pct": abs(worst - entry) / entry, "reason": fills[-1][0] if fills else ""}


def settle(r, side, costs=Costs(), funding_rate=0.0):
    """Net result in R. funding_rate: sum of rates settled while held; longs pay positive rates."""
    cost = ((r["entry"] + r["exit_notional"]) * (costs.taker + costs.slippage) + side * funding_rate * r["entry"]) / r["risk"]
    return {"cost_r": cost, "net_r": r["gross_r"] - cost}


def units():
    """Every (family, mode, timeframe, parameter) under test."""
    return [(f, m, tf, p) for f, (ps, _) in {**FAMILIES, **BASELINES}.items() for m in TFS for tf in TFS[m] for p in ps]


def cfg(f, m, tf, p):
    return f"{f}|{m}|{tf}|{p:g}"


def parse(c):
    f, m, tf, p = c.split("|")
    return f, m, tf, (int(p) if f in ("sweep_reclaim", "breakout", "simple_momentum", "random_entry") else float(p))


RULES = hashlib.sha256(inspect.getsource(sys.modules[__name__]).replace("\r\n", "\n").encode()).hexdigest()[:12]      # stamps every recorded signal with the rules that made it
