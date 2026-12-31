"""Event-driven backtest on 5m bars. Entry at the first 5m open after the signal bar closes."""
from __future__ import annotations
import numpy as np, pandas as pd
from .config import Costs, Exit, TF_MIN
from .position import Position


class Bars:
    """Arrays for fast stepping."""
    def __init__(self, b5: pd.DataFrame, funding: pd.DataFrame | None):
        self.ts = b5.index.as_unit("ms").asi8
        self.o, self.h, self.l, self.c = (b5[k].to_numpy(float) for k in ("open", "high", "low", "close"))
        if funding is None or not len(funding):
            self.f_ts, self.f_cum = np.array([0]), np.array([0.0])
        else:
            self.f_ts = funding.index.as_unit("ms").asi8
            self.f_cum = np.cumsum(funding.last_funding_rate.to_numpy(float))

    def funding(self, t0, t1):
        """Sum of funding rates settled in (t0, t1]; longs pay positive rates."""
        a, b = np.searchsorted(self.f_ts, [t0, t1], side="right")
        cum = lambda i: self.f_cum[i - 1] if i > 0 else 0.0
        return cum(b) - cum(a)


def run(bars: Bars, f: pd.DataFrame, sig: pd.Series, ex: Exit, tf: str, costs: Costs,
        regimes: pd.Series | None = None) -> pd.DataFrame:
    idx = np.flatnonzero(sig.to_numpy() != 0)
    if not len(idx):
        return pd.DataFrame(columns=["entry_ts", "exit_ts", "side", "gross_r", "cost_r", "net_r", "reason", "regime"])
    close_ts = pd.DatetimeIndex(f.close_ts).as_unit("ms").asi8
    side, atr = sig.to_numpy(), f.atr.to_numpy(float)
    reg = regimes.to_numpy() if regimes is not None else None
    hold_ms = ex.max_bars * TF_MIN[tf] * 60_000
    free_at, rows, n = 0, [], len(bars.ts)
    for i in idx:
        t = close_ts[i]
        if t < free_at or not atr[i] > 0:
            continue
        j = int(np.searchsorted(bars.ts, t))
        if j >= n or bars.ts[j] != t:                 # no bar right after the signal: no trade
            continue
        s = int(side[i])
        entry = bars.o[j]
        p = Position(s, entry, ex.stop_atr * atr[i], atr[i], ex)
        fills, k = [], j
        while True:
            got = p.step(bars.o[k], bars.h[k], bars.l[k])
            fills += got
            if p.remaining <= 1e-9:
                break
            if k + 1 >= n or bars.ts[k] + 300_000 - t >= hold_ms:
                fills.append(("time" if k + 1 < n else "open_at_end", bars.c[k], p.remaining))
                break
            p.stop = p.desired_stop()
            k += 1
        t1 = bars.ts[k] + 300_000
        gross = sum(s * (px - entry) * q for _, px, q in fills)
        exit_notional = sum(px * q for _, px, q in fills)
        cost = (entry + exit_notional) * (costs.taker + costs.slippage)
        cost += s * bars.funding(t, t1 - 1) * entry
        rows.append((t, t1, s, gross / p.risk, cost / p.risk, (gross - cost) / p.risk, fills[-1][0],
                     reg[i] if reg is not None else "", p.risk / entry, entry, exit_notional))
        free_at = t1
    d = pd.DataFrame(rows, columns=["entry_ts", "exit_ts", "side", "gross_r", "cost_r", "net_r", "reason", "regime", "risk_pct", "entry", "exit"])
    for c in ("entry_ts", "exit_ts"):
        d[c] = pd.to_datetime(d[c], unit="ms", utc=True)
    return d
