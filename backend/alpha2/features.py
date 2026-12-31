"""Causal features. Row t uses only data available when bar t has closed."""
from __future__ import annotations
import numpy as np, pandas as pd
from .config import TF_MIN


def resample(b5: pd.DataFrame, tf: str) -> pd.DataFrame:
    """Bars labelled by open time. Bars missing any 5m child are dropped."""
    n = TF_MIN[tf] // 5
    if n == 1:
        out = b5.copy()
    else:
        g = b5.resample(f"{TF_MIN[tf]}min", label="left", closed="left")
        out = g.agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum",
                     "quote_volume": "sum", "taker_buy_volume": "sum"})
        out = out[g.size() == n]
    return out


def ema(s, n):
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def zscore(s, n):
    return (s - s.rolling(n).mean()) / s.rolling(n).std().replace(0, np.nan)


def crossed(cond: pd.Series) -> pd.Series:
    """True only on the bar where cond becomes true."""
    c = cond.fillna(False).astype(bool)
    return c & ~c.shift(1, fill_value=False)


def kalman_slope(logp: np.ndarray, q=1e-4, r=1.0) -> np.ndarray:
    """Local linear trend filter, steady ratio q/r; returns filtered slope."""
    lvl, sl = logp[0], 0.0
    P = np.eye(2)
    out = np.empty(len(logp))
    for i, z in enumerate(logp):
        lvl += sl
        p00 = P[0, 0] + 2 * P[0, 1] + P[1, 1] + q
        p01 = P[0, 1] + P[1, 1]
        p11 = P[1, 1] + q * 0.01
        s = p00 + r
        k0, k1 = p00 / s, p01 / s
        e = z - lvl
        lvl += k0 * e
        sl += k1 * e
        P[0, 0], P[0, 1], P[1, 1] = (1 - k0) * p00, (1 - k0) * p01, p11 - k1 * p01
        out[i] = sl
    return out


def build(b5: pd.DataFrame, tf: str, funding: pd.DataFrame | None = None,
          metrics: pd.DataFrame | None = None, pivot: int = 3) -> pd.DataFrame:
    f = resample(b5, tf)
    o, h, l, c, v = f.open, f.high, f.low, f.close, f.volume
    f["close_ts"] = f.index + pd.Timedelta(minutes=TF_MIN[tf])
    pc = c.shift(1)
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    f["atr"] = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    f["atr_pct"] = f.atr / c
    f["ret"] = np.log(c / pc)
    for n in (20, 50, 200):
        f[f"ema{n}"] = ema(c, n)
    up, dn = h.diff(), -l.diff()
    pdm = up.where((up > dn) & (up > 0), 0.0).ewm(alpha=1 / 14, adjust=False).mean()
    mdm = dn.where((dn > up) & (dn > 0), 0.0).ewm(alpha=1 / 14, adjust=False).mean()
    dip, dim = pdm / f.atr, mdm / f.atr
    f["adx"] = (100 * (dip - dim).abs() / (dip + dim).replace(0, np.nan)).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    d = c.diff()
    g_ = d.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    b_ = (-d.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    f["rsi"] = 100 - 100 / (1 + g_ / b_.replace(0, np.nan))
    f["bb_z"] = zscore(c, 20)
    f["bb_width"] = 4 * c.rolling(20).std() / c.rolling(20).mean()
    f["width_rank"] = f.bb_width.rolling(120).rank(pct=True)
    f["vol_rank"] = f.atr_pct.rolling(250).rank(pct=True)
    f["mom30"], f["mom90"] = np.log(c / c.shift(30)), np.log(c / c.shift(90))
    # order flow from exchange-reported taker volume
    f["delta"] = 2 * f.taker_buy_volume - v
    f["delta_ratio"] = f.delta / v.replace(0, np.nan)
    f["delta_z"] = zscore(f.delta_ratio, 50)
    f["cvd20"] = f.delta.rolling(20).sum() / v.rolling(20).sum()
    f["vol_z"] = zscore(np.log(v.replace(0, np.nan)), 50)
    # rolling VWAP over one day of bars
    nd = 1440 // TF_MIN[tf]
    nv = max(nd, 6)
    vw = f.quote_volume.rolling(nv).sum() / v.rolling(nv).sum()
    f["vwap"] = vw
    f["vwap_dev"] = (c - vw) / f.atr
    # confirmed swing pivots (known only `pivot` bars later)
    w = 2 * pivot + 1
    ph = h.shift(pivot).where(h.shift(pivot) == h.rolling(w).max())
    pl = l.shift(pivot).where(l.shift(pivot) == l.rolling(w).min())
    f["swing_high"], f["swing_low"] = ph.ffill(), pl.ffill()
    bu = (c > f.swing_high) & (pc <= f.swing_high.shift(1).fillna(np.inf))
    bd = (c < f.swing_low) & (pc >= f.swing_low.shift(1).fillna(-np.inf))
    f["bos"] = np.where(bu, 1, np.where(bd, -1, 0))
    st = pd.Series(f.bos, index=f.index).replace(0, np.nan).ffill()
    f["structure"] = st.fillna(0)
    f["choch"] = np.where((f.bos != 0) & (f.structure.shift(1) == -f.bos), f.bos, 0)
    # fair value gaps: three-bar imbalance of at least a quarter ATR
    gu, gd = l - h.shift(2), l.shift(2) - h
    isu, isd = gu > 0.25 * f.atr, gd > 0.25 * f.atr
    f["fvg_up_top"], f["fvg_up_bot"] = l.where(isu).ffill(limit=30), h.shift(2).where(isu).ffill(limit=30)
    f["fvg_dn_bot"], f["fvg_dn_top"] = h.where(isd).ffill(limit=30), l.shift(2).where(isd).ffill(limit=30)
    f["fvg_new"] = np.where(isu, 1, np.where(isd, -1, 0))
    # order block: last opposite candle before a displacement break of structure
    disp = (c - o).abs() > 1.2 * f.atr
    down_h, down_l = h.where(c < o).ffill(), l.where(c < o).ffill()
    up_h, up_l = h.where(c > o).ffill(), l.where(c > o).ffill()
    ou, od = bu & disp, bd & disp
    f["ob_up_top"], f["ob_up_bot"] = down_h.shift(1).where(ou).ffill(limit=40), down_l.shift(1).where(ou).ffill(limit=40)
    f["ob_dn_bot"], f["ob_dn_top"] = up_l.shift(1).where(od).ffill(limit=40), up_h.shift(1).where(od).ffill(limit=40)
    f["ob_new"] = np.where(ou, 1, np.where(od, -1, 0))
    for n in (20, 50):
        f[f"hh{n}"], f[f"ll{n}"] = h.rolling(n).max().shift(1), l.rolling(n).min().shift(1)
    f["kslope"] = kalman_slope(np.log(c.to_numpy())) / f.atr_pct if len(f) else np.nan
    # derivatives, joined on what was already published at bar close
    ct = pd.DataFrame({"close_ts": f.close_ts.to_numpy()})
    unit = ct.close_ts.dtype
    f["funding"] = np.nan
    for k in ("oi_chg", "oi_z", "crowd_z", "top_z"):
        f[k] = np.nan
    if funding is not None and len(funding):
        fu = funding[["last_funding_rate"]].copy()
        fu["fz"] = zscore(fu.last_funding_rate, 90)
        fu = fu.rename_axis("ts").reset_index()
        fu["ts"] = fu.ts.astype(unit)
        j = pd.merge_asof(ct, fu, left_on="close_ts", right_on="ts", tolerance=pd.Timedelta("9h"))
        f["funding"], f["funding_z"] = j.last_funding_rate.to_numpy(), j.fz.to_numpy()
    else:
        f["funding_z"] = np.nan
    if metrics is not None and len(metrics):
        cols = {"sum_open_interest": "oi", "count_long_short_ratio": "ls", "sum_toptrader_long_short_ratio": "top"}
        m = metrics[list(cols)].rename(columns=cols)
        m = m.where(m > 0).rename_axis("ts").reset_index()
        m["ts"] = (m.ts + pd.Timedelta("5min")).astype(unit)       # publication lag allowance
        j = pd.merge_asof(ct, m, left_on="close_ts", right_on="ts", tolerance=pd.Timedelta("30min"))
        j.index = f.index
        f["oi_chg"] = np.log(j.oi / j.oi.shift(6))
        f["oi_z"] = zscore(f.oi_chg, 200)
        f["crowd_z"] = zscore(np.log(j.ls), 200)
        f["top_z"] = zscore(np.log(j.top), 200)
    return f
