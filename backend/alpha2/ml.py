"""LightGBM challenger: predicts the volatility-scaled 24h return from all features.
Retrained before each fold, with a purge equal to the label horizon."""
from __future__ import annotations
import numpy as np, pandas as pd
import lightgbm as lgb
from . import features, regime, simulate
from .config import TREND

H = 24
GROUPS = {"price": ["ret", "adx", "rsi", "bb_z", "bb_width", "width_rank", "vol_rank", "atr_pct", "e1", "e2", "e3", "mom30", "mom90", "kslope", "vwap_dev"],
          "order flow": ["delta_ratio", "delta_z", "cvd20", "vol_z"],
          "structure": ["structure", "bos", "choch", "dsh", "dsl"],
          "derivatives": ["funding", "funding_z", "oi_chg", "oi_z", "crowd_z", "top_z"], "clock": ["hour", "dow"]}
COLS = sum(GROUPS.values(), [])
QS = (0.90, 0.97)
P = dict(objective="huber", learning_rate=0.03, num_leaves=15, min_data_in_leaf=400, feature_fraction=0.6, bagging_fraction=0.7,
         bagging_freq=1, lambda_l2=10, verbosity=-1, seed=11, num_threads=4, deterministic=True)


def matrix(F):
    X = F.copy()
    X["e1"], X["e2"], X["e3"] = ((F.close - F[f"ema{n}"]) / F.atr for n in (20, 50, 200))
    X["dsh"], X["dsl"] = (F.swing_high - F.close) / F.atr, (F.close - F.swing_low) / F.atr
    X["hour"], X["dow"] = F.index.hour, F.index.dayofweek
    return X[COLS].astype(float)


def _ic(p, y):
    ok = np.isfinite(y)
    return float(pd.Series(p[ok]).corr(pd.Series(y[ok]), method="spearman"))


def walk_forward(root, load, symbols, folds, costs, end="dev"):
    from .config import Gates
    data = {}
    for s in symbols:
        b, fu, m = load(root, s, Gates().dev_end if end == "dev" else None)
        F = features.build(b, "1h", fu, m)
        y = (np.log(F.close.shift(-H) / F.close) / (F.atr_pct * np.sqrt(H))).clip(-4, 4)
        data[s] = (F, matrix(F), y, simulate.Bars(b, fu), regime.classify(F))
    trades, info = [], {"folds": []}
    sigs = {(s, q): pd.Series(0, index=data[s][0].index, dtype=np.int8) for s in symbols for q in QS}
    for a, z in folds:
        cut = a - pd.Timedelta(hours=H + 1)
        tr = [(X[X.index < cut], y[y.index < cut]) for _, X, y, _, _ in data.values()]
        Xt, yt = pd.concat([x for x, _ in tr]), pd.concat([y for _, y in tr])
        ok = yt.notna() & Xt.atr_pct.notna() & Xt.e3.notna()
        Xt, yt = Xt[ok], yt[ok]
        mdl = lgb.train(P, lgb.Dataset(Xt, yt), 200)
        pt = mdl.predict(Xt)
        row = {"start": str(a.date()), "train_rows": len(Xt), "ic": {}}
        abl = {}
        if a.month == 1:
            for g, cols in GROUPS.items():
                keep = [c for c in COLS if c not in cols]
                abl[g] = (lgb.train(P, lgb.Dataset(Xt[keep], yt), 200), keep)
        row["ablation"] = {g: [] for g in abl}
        for s in symbols:
            F, X, y, _, _ = data[s]
            w = (F.close_ts >= a) & (F.close_ts < z)
            p = mdl.predict(X[w])
            row["ic"][s] = _ic(p, y[w].to_numpy())
            for g, (mm, keep) in abl.items():
                row["ablation"][g].append(_ic(mm.predict(X[w][keep]), y[w].to_numpy()))
            for q in QS:
                th = np.quantile(np.abs(pt), q)
                sigs[s, q].loc[w] = np.where(p > th, 1, np.where(p < -th, -1, 0)).astype(np.int8)
        row["ablation"] = {g: float(np.mean(v)) for g, v in row["ablation"].items()}
        row["mean_ic"] = float(np.mean(list(row["ic"].values())))
        info["folds"].append(row)
    for (s, q), sg in sigs.items():
        F, _, _, bars, rg = data[s]
        t = simulate.run(bars, F, sg, TREND, "1h", costs, rg)
        t["cfg"], t["family"], t["symbol"] = f"lightgbm|{q}|1h", "lightgbm", s
        trades.append(t[t.reason != "open_at_end"])
    info["mean_ic"] = float(np.mean([r["mean_ic"] for r in info["folds"]]))
    return pd.concat(trades, ignore_index=True), info
