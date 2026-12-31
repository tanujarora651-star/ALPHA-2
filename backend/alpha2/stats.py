from __future__ import annotations
import numpy as np, pandas as pd
from scipy import stats as ss

RISK = 0.0025


def daily_r(tr: pd.DataFrame, start=None, end=None, col="net_r") -> pd.Series:
    if not len(tr):
        return pd.Series(dtype=float)
    d = tr.groupby(tr.exit_ts.dt.floor("D"))[col].sum()
    return d.reindex(pd.date_range(start or d.index[0], end or d.index[-1], freq="D", tz=None if start is None else "UTC"), fill_value=0.0)


def boot_lower(tr: pd.DataFrame, n=2000, q=(0.05, 0.95), seed=7, col="net_r") -> tuple[float, float]:
    """Bootstrap of mean R, resampling whole weeks so that correlated trades stay together."""
    if len(tr) < 5:
        return (float("nan"),) * 2
    g = tr.groupby(tr.entry_ts.dt.tz_localize(None).dt.to_period("W"))[col].agg(["sum", "count"]).to_numpy(float)
    ix = np.random.default_rng(seed).integers(0, len(g), (n, len(g)))
    m = g[ix].sum(axis=1)
    return tuple(float(x) for x in np.quantile(m[:, 0] / m[:, 1], q))


def deflated_sharpe(d: pd.Series, trial_srs: np.ndarray) -> float:
    """Bailey & Lopez de Prado: probability that the true daily Sharpe beats the best
    expected from this many worthless trials."""
    x = d.to_numpy()
    if len(x) < 30 or x.std() == 0:
        return 0.0
    sr, n = x.mean() / x.std(ddof=1), max(len(trial_srs), 2)
    g = 0.5772156649
    sr0 = np.std(trial_srs, ddof=1) * ((1 - g) * ss.norm.ppf(1 - 1 / n) + g * ss.norm.ppf(1 - 1 / (n * np.e)))
    den = np.sqrt(max(1e-9, 1 - ss.skew(x) * sr + (ss.kurtosis(x, fisher=False) - 1) / 4 * sr ** 2))
    return float(ss.norm.cdf((sr - sr0) * np.sqrt(len(x) - 1) / den))


def summary(tr: pd.DataFrame, start=None, end=None) -> dict:
    if not len(tr):
        return {"n": 0}
    r = tr.net_r
    d = daily_r(tr, start, end) * RISK
    eq = (1 + d).cumprod()
    dd = eq / eq.cummax().clip(lower=1) - 1
    neg = d[d < 0]
    lo, hi = boot_lower(tr)
    uw = (dd < 0).astype(int)
    longest = int(uw.groupby((uw == 0).cumsum()).sum().max())
    w, l = r[r > 0].sum(), -r[r <= 0].sum()
    return {"n": len(tr), "win_rate": float((r > 0).mean()), "mean_r": float(r.mean()), "mean_r_lo": lo, "mean_r_hi": hi,
            "gross_r": float(tr.gross_r.mean()), "cost_r": float(tr.cost_r.mean()), "profit_factor": float(w / l) if l > 0 else None,
            "total_return": float(eq.iloc[-1] - 1), "max_drawdown": float(dd.min()), "longest_underwater_days": longest,
            "sharpe": float(d.mean() / d.std() * np.sqrt(365)) if d.std() > 0 else 0.0,
            "sortino": float(d.mean() / np.sqrt((neg ** 2).sum() / len(d)) * np.sqrt(365)) if len(neg) else None,
            "worst_r": float(r.min()), "tail5_r": float(r[r <= r.quantile(0.05)].mean())}


def risk_of_ruin(r: np.ndarray, ruin=0.05, trades=500, paths=4000, seed=3) -> float:
    """Chance of touching the drawdown suspension level within `trades` trades."""
    if len(r) < 20:
        return float("nan")
    x = np.random.default_rng(seed).choice(r, (paths, trades)) * RISK
    eq = np.cumprod(1 + x, axis=1)
    pk = np.maximum.accumulate(np.maximum(eq, 1), axis=1)
    return float(((eq / pk - 1).min(axis=1) <= -ruin).mean())
