"""Strategy research. Stages:
  dev      all configs on data before Gates.dev_end; walk-forward selection
  holdout  frozen configs on data from Gates.dev_end on; allowed once per code hash
Usage: python -m alpha2.research <parquet dir> <out dir> dev|holdout
"""
from __future__ import annotations
import hashlib, json, sys, time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import numpy as np, pandas as pd
from . import brains, features, integrity, ml, regime, simulate, stats
from .config import Costs, Gates, SYMBOLS
from .strategies import BY_NAME, FAMILIES

G, C = Gates(), Costs()
FUSION_T = 2.0


def load(root: Path, sym: str, end: str | None):
    b, f, m = (pd.read_parquet(root / f"{sym}_{k}.parquet") for k in ("5m", "funding", "metrics"))
    if end:
        e = pd.Timestamp(end, tz="UTC")
        b, f, m = b[b.index < e], f[f.index < e], m[m.index < e]
    return b, f, m


def cfg_id(fam, p, tf):
    return f"{fam}|{p}|{tf}"


def _job(a):
    root, sym, tf, end, only, start = a
    b, fu, m = load(root, sym, end)
    F = features.build(b, tf, fu, m)
    rg = regime.classify(F)
    bars, out = simulate.Bars(b, fu), []
    for fam in FAMILIES:
        if tf not in fam.tfs:
            continue
        for p in fam.params:
            cid = cfg_id(fam.name, p, tf)
            if only is not None and cid not in only:
                continue
            sig = fam.fn(F, p)
            if start:
                sig = sig.where(F.close_ts >= pd.Timestamp(start, tz="UTC"), 0)
            t = simulate.run(bars, F, sig, fam.exit, tf, C, rg)
            t["cfg"], t["family"], t["symbol"] = cid, fam.name, sym
            out.append(t[t.reason != "open_at_end"])
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def all_trades(root, end, only=None, start=None):
    jobs = [(root, s, tf, end, only, start) for tf in ("15m", "1h", "4h") for s in SYMBOLS]
    with ProcessPoolExecutor(4) as ex:
        return pd.concat([x for x in ex.map(_job, jobs) if len(x)], ignore_index=True)


def tstat(tr):
    """Selection score: weekly-clustered t statistic of net R."""
    if len(tr) < 30:
        return -9.0
    w = tr.groupby(tr.entry_ts.dt.tz_localize(None).dt.to_period("W")).net_r.sum()
    return float(w.mean() / w.std() * np.sqrt(len(w))) if w.std() > 0 else -9.0


def folds():
    s, e = pd.Timestamp(G.first_test, tz="UTC"), pd.Timestamp(G.dev_end, tz="UTC")
    while s < e:
        n = min(s + pd.DateOffset(months=G.fold_months), e)
        yield s, n
        s = n


def walk_forward(tr):
    """Each fold uses the config with the best t statistic on trades CLOSED before the fold."""
    parts, picks = [], []
    for s, e in folds():
        past = tr[tr.exit_ts < s]
        sc = {c: tstat(g) for c, g in past.groupby("cfg")}
        if not sc:
            continue
        best = max(sc, key=sc.get)
        o = tr[(tr.cfg == best) & (tr.entry_ts >= s) & (tr.entry_ts < e)]
        parts.append(o)
        picks.append({"start": str(s.date()), "cfg": best, "train_t": sc[best], "n": len(o), "mean_r": float(o.net_r.mean()) if len(o) else 0.0})
    return pd.concat(parts, ignore_index=True), picks


def member_families(tr, before=None):
    """Fusion members: families whose best config has t >= FUSION_T on past trades."""
    past = tr if before is None else tr[tr.exit_ts < before]
    out = []
    for name, g in past[past.family != "random_entry"].groupby("family"):
        sc = {c: tstat(x) for c, x in g.groupby("cfg")}
        b = max(sc, key=sc.get)
        if sc[b] >= FUSION_T:
            out.append(b)
    return out


def fusion(tr):
    """Portfolio of all families that qualified on past data, re-chosen before each fold."""
    parts, picks = [], []
    for s, e in folds():
        m = member_families(tr, s)
        o = tr[tr.cfg.isin(m) & (tr.entry_ts >= s) & (tr.entry_ts < e)]
        parts.append(o)
        picks.append({"start": str(s.date()), "cfg": " + ".join(m), "train_t": None, "n": len(o), "mean_r": float(o.net_r.mean()) if len(o) else 0.0})
    return pd.concat(parts, ignore_index=True), picks


def stress(tr, k):
    return float((tr.gross_r - tr.cost_r * k).mean()) if len(tr) else 0.0


def dev(root: Path, out: Path):
    t0 = time.time()
    audit = {s: integrity.audit_bars(load(root, s, None)[0]) for s in SYMBOLS}
    tr = all_trades(root, G.dev_end)
    mltr, mlinfo = ml.walk_forward(root, load, SYMBOLS, list(folds()), C)
    tr = pd.concat([tr, mltr], ignore_index=True)
    tr.to_parquet(out / "dev_trades.parquet")
    first = pd.Timestamp(G.first_test, tz="UTC")
    span = (first, pd.Timestamp(G.dev_end, tz="UTC") - pd.Timedelta("1D"))
    srs = []
    for c, g in tr[tr.family != "random_entry"].groupby("cfg"):
        d = stats.daily_r(g[g.exit_ts >= first], *span)
        srs.append(d.mean() / d.std() if len(d) and d.std() > 0 else 0.0)
    srs = np.array(srs)
    res = {}
    for name, g in [*tr.groupby("family"), ("alpha_fusion", tr)]:
        fus = name == "alpha_fusion"
        o, picks = fusion(tr) if fus else walk_forward(g)
        s = stats.summary(o, *span)
        d = stats.daily_r(o, *span)
        s["deflated_sharpe"] = stats.deflated_sharpe(d, srs)
        s["positive_folds"] = float(np.mean([p["mean_r"] > 0 for p in picks]))
        s["mean_r_at_1.5x_cost"], s["mean_r_at_2x_cost"] = stress(o, 1.5), stress(o, 2)
        s["risk_of_ruin_500"] = stats.risk_of_ruin(o.net_r.to_numpy())
        gates = {"trades": s["n"] >= G.min_trades, "mean R lower bound": s["mean_r_lo"] > G.min_mean_r_lower95,
                 "profit factor": (s["profit_factor"] or 0) >= G.min_profit_factor, "deflated Sharpe": s["deflated_sharpe"] >= G.min_deflated_sharpe,
                 "positive folds": s["positive_folds"] >= G.min_positive_folds, "1.5x cost": s["mean_r_at_1.5x_cost"] > 0}
        sc = {} if fus else {c: tstat(x) for c, x in g.groupby("cfg")}
        frozen = member_families(tr) if fus else max(sc, key=sc.get)
        res[name] = {"walk_forward": s, "gates": {k: bool(v) for k, v in gates.items()}, "folds": picks, "frozen_config": frozen,
                     "configs": {c: {"t": sc[c], "mean_r": float(x.net_r.mean()), "n": len(x)} for c, x in ([] if fus else g.groupby("cfg"))},
                     "by_regime": {k: {"n": len(x), "mean_r": float(x.net_r.mean())} for k, x in o.groupby("regime") if k},
                     "by_symbol": {k: {"n": len(x), "mean_r": float(x.net_r.mean())} for k, x in o.groupby("symbol")},
                     "equity": [[str(i.date()), round(float(v), 5)] for i, v in (1 + d * stats.RISK).cumprod().iloc[::7].items()]}
        o.to_parquet(out / f"wf_{name}.parquet")
    ic = brain_ic(root)
    r = {"gates": G.__dict__, "costs": C.__dict__, "trials": int(len(srs)) + 1, "families": res, "brain_ic": ic, "ml": mlinfo, "data_audit": audit,
         "seconds": time.time() - t0}
    (out / "dev.json").write_text(json.dumps(r, indent=1, default=float))
    for k, v in sorted(res.items(), key=lambda kv: -kv[1]["walk_forward"].get("mean_r", -9)):
        s = v["walk_forward"]
        print(f"{k:22}{s['n']:6}  R {s['mean_r']:+.3f} [{s['mean_r_lo']:+.3f},{s['mean_r_hi']:+.3f}] gross {s['gross_r']:+.3f} PF {s['profit_factor'] or 0:.2f}"
              f" SR {s['sharpe']:+.2f} DSR {s['deflated_sharpe']:.2f} folds {s['positive_folds']:.2f} pass {sum(v['gates'].values())}/6 {v['frozen_config']}"[:330])
    print("IC", json.dumps(ic, default=float)); print("ML", json.dumps(mlinfo, default=float)[:900]); print("s", r["seconds"], "trials", len(srs))


def _ic_job(a):
    root, sym = a
    b, fu, m = load(root, sym, G.dev_end)
    F = features.build(b, "1h", fu, m)
    S = brains.scores(F)
    out = []
    for h in (4, 24):
        fwd = np.log(F.close.shift(-h) / F.close) / F.atr_pct
        for k in S:
            x = pd.DataFrame({"s": S[k], "y": fwd}).dropna()
            x = x[x.index >= pd.Timestamp(G.first_test, tz="UTC")]
            # Centre ranks over the whole sample, not within each month: a within-month
            # correlation is biased against trend scores and in favour of contrarian ones.
            z = x.rank(pct=True) - 0.5
            for mth, g in z.groupby(z.index.tz_localize(None).to_period("M")):
                out.append((k, h, str(mth), 12 * (g.s * g.y).mean()))
    return out


def brain_ic(root):
    """Monthly rank correlation between each engine's score and the later return, averaged over markets."""
    with ProcessPoolExecutor(4) as ex:
        d = pd.DataFrame(sum(ex.map(_ic_job, [(root, s) for s in SYMBOLS]), []), columns=["b", "h", "m", "ic"])
    d = d.groupby(["b", "h", "m"]).ic.mean().reset_index()
    out = {}
    for (b, h), g in d.groupby(["b", "h"]):
        t = g.ic.mean() / g.ic.std() * np.sqrt(len(g))
        out.setdefault(b, {})[f"{h}h"] = {"ic": float(g.ic.mean()), "t": float(t), "months": len(g)}
    # an engine earns weight only for a positive, significant 24h correlation
    for b in out:
        x = out[b]["24h"]
        out[b]["weight"] = max(0.0, x["ic"]) if x["t"] > 2.4 else 0.0     # 2.4: Bonferroni over six engines
    return out


def holdout(root: Path, out: Path):
    ledger = out / "holdout_ledger.json"
    if ledger.exists():
        raise SystemExit("The holdout has already been read. Reading it again would make it training data.")
    devr = json.loads((out / "dev.json").read_text())
    frozen = {k: v["frozen_config"] for k, v in devr["families"].items()}
    ledger.write_text(json.dumps({"opened": pd.Timestamp.now("UTC").isoformat(), "frozen": frozen,
                                  "dev_sha256": hashlib.sha256((out / "dev.json").read_bytes()).hexdigest()}, indent=1))
    singles = {v for k, v in frozen.items() if k != "alpha_fusion"}
    tr = all_trades(root, None, singles, G.dev_end)
    s0 = pd.Timestamp(G.dev_end, tz="UTC")
    mltr, _ = ml.walk_forward(root, load, SYMBOLS, [(s0, pd.Timestamp("2027-01-01", tz="UTC"))], C, end=None)
    tr = pd.concat([tr, mltr[mltr.cfg == frozen.get("lightgbm")]], ignore_index=True)
    tr.to_parquet(out / "holdout_trades.parquet")
    span = (s0, tr.exit_ts.max().floor("D"))
    final = {}
    for name, v in devr["families"].items():
        mine = tr[tr.cfg.isin(frozen[name])] if name == "alpha_fusion" else tr[tr.family == name]
        h = stats.summary(mine, *span)
        hg = {"holdout trades": h["n"] >= G.holdout_min_trades, "holdout mean R": h.get("mean_r", -1) > G.holdout_min_mean_r}
        gates = {**v["gates"], **{k: bool(x) for k, x in hg.items()}}
        status = "CONTROL" if name == "random_entry" else "VALIDATED" if all(gates.values()) else \
                 "EXPERIMENTAL" if (v["walk_forward"]["mean_r"] > 0 and h.get("mean_r", -1) > 0) else "RETIRED"
        fam = BY_NAME.get(name)
        final[name] = {**{k: v[k] for k in ("walk_forward", "frozen_config", "by_regime", "by_symbol", "equity", "folds", "configs")},
                       "category": fam.category if fam else "Portfolio" if name == "alpha_fusion" else "Machine learning",
                       "note": fam.note if fam else "Trades every family that qualified on past data" if name == "alpha_fusion" else "Gradient-boosted trees on all features",
                       "holdout": h, "gates": gates, "status": status}
        print(f"{name:22}{status:13} holdout n {h['n']:4} R {h.get('mean_r', 0):+.3f} [{h.get('mean_r_lo', 0):+.3f},{h.get('mean_r_hi', 0):+.3f}] | wf R {v['walk_forward']['mean_r']:+.3f}")
    reg = {k: devr[k] for k in ("gates", "costs", "trials", "brain_ic", "ml", "data_audit")}
    reg.update(families=final, holdout_span=[str(x.date()) for x in span], created=pd.Timestamp.now("UTC").isoformat())
    (out / "registry.json").write_text(json.dumps(reg, indent=1, default=float))


if __name__ == "__main__":
    root, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    {"dev": dev, "holdout": holdout}[sys.argv[3]](root, out)
