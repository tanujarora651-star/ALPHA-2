"""Probabilistic forecasts: volatility-scaled empirical distributions, tested for coverage.
A directional model is used only where it beat the base rate out of sample."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np, pandas as pd

HORIZONS = [5, 15, 30, 60, 240, 720, 1440]
QS = [0.05, 0.10, 0.25, 0.5, 0.75, 0.90, 0.95]
FLAT = 0.5        # "consolidation" = move smaller than half the expected volatility
FEATS = ["structure", "liquidity", "orderflow", "smart_money", "derivatives", "quant"]


def sigma5(close: pd.Series) -> pd.Series:
    r2 = np.log(close).diff() ** 2
    return np.sqrt(0.5 * r2.ewm(halflife=36).mean() + 0.5 * r2.ewm(halflife=576).mean())


def fit(root: Path, out: Path, train_end="2025-01-01"):
    from sklearn.linear_model import LogisticRegression
    from . import brains, features, research
    cut = pd.Timestamp(train_end, tz="UTC")
    pool, feat = {h: [] for h in HORIZONS}, []
    for s in research.SYMBOLS:
        b, fu, m = research.load(root, s, None)
        lc, sg = np.log(b.close), sigma5(b.close)
        F = features.build(b, "1h", fu, m)
        S = brains.scores(F).fillna(0)
        S.index = F.close_ts - pd.Timedelta("5min")             # last 5m bar inside the hour
        for h in HORIZONS:
            z = ((lc.shift(-h // 5) - lc) / (sg * np.sqrt(h / 5))).iloc[600:].replace([np.inf, -np.inf], np.nan).dropna()
            z = z[z.index.minute == 55]                          # one sample per hour
            pool[h].append(pd.DataFrame({"z": z, "s": s}).join(S, how="inner"))
    res = {"train_end": train_end, "flat": FLAT, "quantiles": QS, "horizons": {}}
    for h in HORIZONS:
        d = pd.concat(pool[h])
        tr, te = d[d.index < cut - pd.Timedelta(minutes=h)], d[d.index >= cut]
        q = np.quantile(tr.z, QS)
        cls = lambda z: np.where(z > FLAT, 2, np.where(z < -FLAT, 0, 1))
        base = np.bincount(cls(tr.z), minlength=3) / len(tr)
        yt = cls(te.z)
        ll0 = -np.log(base[yt])
        lr = LogisticRegression(C=0.1, max_iter=300).fit(tr[FEATS], cls(tr.z))
        p = np.clip(lr.predict_proba(te[FEATS]), 1e-6, 1)
        gain = pd.Series(ll0 + np.log(p[np.arange(len(p)), yt]), index=te.index)
        wk = gain.groupby(gain.index.tz_localize(None).to_period("W")).mean()
        t = float(wk.mean() / wk.std() * np.sqrt(len(wk)))
        use = t > 2.5
        res["horizons"][str(h)] = {
            "q": q.tolist(), "p_down": base[0], "p_flat": base[1], "p_up": base[2], "n_train": len(tr), "n_test": len(te),
            "coverage_80": float(((te.z >= q[1]) & (te.z <= q[5])).mean()), "coverage_90": float(((te.z >= q[0]) & (te.z <= q[6])).mean()),
            "test_freq": (np.bincount(yt, minlength=3) / len(yt)).tolist(), "model_skill_pct": float(100 * gain.mean() / ll0.mean()), "model_t": t,
            "uses_model": bool(use), "coef": lr.coef_.tolist() if use else None, "intercept": lr.intercept_.tolist() if use else None}
        x = res["horizons"][str(h)]
        print(h, f"cov80 {x['coverage_80']:.3f} cov90 {x['coverage_90']:.3f} skill {x['model_skill_pct']:+.3f}% t {t:+.2f} base {base.round(3)} test {np.round(x['test_freq'], 3)}")
    (out / "oracle.json").write_text(json.dumps(res, indent=1))


def forecast(model: dict, close5: pd.Series, scores: pd.Series | None) -> list[dict]:
    px, sg = float(close5.iloc[-1]), float(sigma5(close5).iloc[-1])
    out = []
    for h in HORIZONS:
        m = model["horizons"][str(h)]
        s = sg * np.sqrt(h / 5)
        p = np.array([m["p_down"], m["p_flat"], m["p_up"]])
        if m["uses_model"] and scores is not None:
            e = np.array(m["coef"]) @ scores[FEATS].fillna(0).to_numpy(float) + np.array(m["intercept"])
            p = np.exp(e - e.max())
            p /= p.sum()
        out.append({"minutes": h, "p_down": float(p[0]), "p_flat": float(p[1]), "p_up": float(p[2]), "flat_band_pct": 100 * model["flat"] * s,
                    "quantiles": {str(q): px * float(np.exp(z * s)) for q, z in zip(QS, m["q"])}, "price": px,
                    "coverage_80_tested": m["coverage_80"], "directional_model": m["uses_model"]})
    return out


if __name__ == "__main__":
    fit(Path(sys.argv[1]), Path(sys.argv[2]))
