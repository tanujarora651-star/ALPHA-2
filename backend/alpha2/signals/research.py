"""Walk-forward test of the scalp and intraday setups on 1-minute futures bars, 2021 to 2025.

  python -m alpha2.signals.research fetch|run <data dir> [<out.json>]

2026 is not touched: that period was already opened once for the older strategies, so it can no longer
serve as an unseen test. Fresh evidence comes only from the live journal (see desk.py)."""
from __future__ import annotations
import json, sys, time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import httpx, numpy as np, pandas as pd
from .. import archive, stats
from ..config import Costs, Gates, SYMBOLS
from ..research import folds, stress, tstat, walk_forward
from ..simulate import Bars
from ..tls import context
from . import model as M

G, C, OLD_TRIALS = Gates(), Costs(), 77
SPAN = ("2021-01", "2025-12")


def fetch(root: Path):
    (root / "parquet").mkdir(parents=True, exist_ok=True)
    for s in SYMBOLS:
        with httpx.Client(timeout=60, verify=context()) as c:
            k, fk = ([x for x in archive.list_keys(c, f"{archive.UM}/monthly/{d}/") if SPAN[0] <= x[-11:-4] <= SPAN[1]] for d in (f"klines/{s}/1m", f"fundingRate/{s}"))
        d = archive._load(k, root / "cache", archive.KCOLS)
        d["ts"] = pd.to_datetime(d.open_time, unit="ms", utc=True)
        d.drop_duplicates("ts").set_index("ts").sort_index()[M.COLS].astype(float).to_parquet(root / "parquet" / f"{s}_1m.parquet")
        f = archive._load(fk, root / "cache", ["calc_time", "funding_interval_hours", "last_funding_rate"])
        f["ts"] = pd.to_datetime(f.calc_time, unit="ms", utc=True).dt.floor("min")
        f.drop_duplicates("ts").set_index("ts").sort_index()[["last_funding_rate"]].astype(float).to_parquet(root / "parquet" / f"{s}_funding.parquet")
        print(s, len(d), flush=True)


def simulate(arr, bars: Bars, f: pd.DataFrame, sig: pd.DataFrame, mode, tf, gated=True, delay=0):
    """One position at a time per configuration and market. gated: skip setups whose costs are too high."""
    idx = np.flatnonzero(sig.side.to_numpy())
    close = pd.DatetimeIndex(f.close_ts).as_unit("ms").asi8
    side, lvl, ref, atr, t4 = sig.side.to_numpy(), sig.level.to_numpy(float), f.close.to_numpy(float), f.atr.to_numpy(float), f.t4h.to_numpy(float)
    rank, (o, h, l, c) = f.vol_rank.to_numpy(float), arr
    free, rows, missed, n = 0, [], 0, len(o)
    for i in idx:
        t = close[i]
        if t < free:
            continue
        p = M.plan(ref[i], int(side[i]), lvl[i], atr[i], mode, tf, C)
        if gated and not p["eligible"]:
            continue
        j = int(np.searchsorted(bars.ts, t))
        e = j + p["expiry_min"] + p["hold_min"] + delay + 1
        if e >= n or bars.ts[j] != t or bars.ts[e] - t != (e - j) * 60_000:      # a hole in the data: no trade
            continue
        r = M.play(o, h, l, c, j, n, p, delay)
        if r["status"] == "MISSED":
            missed += 1
            free = t + p["expiry_min"] * 60_000
            continue
        t0, t1 = bars.ts[r["entry_i"]], bars.ts[r["exit_i"]] + 60_000
        z = M.settle(r, p["side"], C, bars.funding(t0 - 1, t1 - 1))
        rows.append((t0, t1, p["side"], r["gross_r"], z["cost_r"], z["net_r"], r["reason"], ("up" if t4[i] > 0 else "down" if t4[i] < 0 else "mixed") + (", volatile" if rank[i] > 0.7 else ", calm"), p["eligible"], r["mae_pct"], p["risk_pct"]))
        free = t1
    d = pd.DataFrame(rows, columns=["entry_ts", "exit_ts", "side", "gross_r", "cost_r", "net_r", "reason", "regime", "eligible", "mae_pct", "risk_pct"])
    for k in ("entry_ts", "exit_ts"):
        d[k] = pd.to_datetime(d[k], unit="ms", utc=True)
    return d, missed


def _job(a):
    root, sym, mode, tf = a
    m1, fu = pd.read_parquet(root / f"{sym}_1m.parquet"), pd.read_parquet(root / f"{sym}_funding.parquet")
    f, b = M.build(m1, tf), Bars(m1, fu)
    arr = tuple(x.tolist() for x in (b.o, b.h, b.l, b.c))
    out, miss = {"gated": [], "all": [], "late": []}, {}
    for fam, m, t, p in M.units():
        if (m, t) != (mode, tf):
            continue
        s, cid = M.signals(f, fam, p), M.cfg(fam, m, t, p)
        for k, kw in (("gated", {}), ("late", {"delay": 1}), ("all", {"gated": False})):
            d, ms = simulate(arr, b, f, s, m, t, **kw)
            out[k].append(d.assign(cfg=cid, family=f"{fam}|{m}", symbol=sym))
            if k == "gated":
                miss[cid] = ms
    num = dict.fromkeys(("side", "gross_r", "cost_r", "net_r", "mae_pct", "risk_pct"), float) | {"eligible": bool}      # empty frames would turn columns into objects
    return {k: pd.concat([x.astype(num) for x in v], ignore_index=True) for k, v in out.items()}, miss


def judge(name, tr, late, everything, miss, srs):
    first, last = pd.Timestamp(G.first_test, tz="UTC"), pd.Timestamp(G.dev_end, tz="UTC") - pd.Timedelta("1D")
    o, picks = walk_forward(tr) if len(tr) else (tr, [])
    s = stats.summary(o, first, last)
    raw = everything[everything.entry_ts >= first]
    r = {"walk_forward": s, "folds": picks, "all_setups": {"n": len(raw), "gross_r": float(raw.gross_r.mean()), "cost_r": float(raw.cost_r.mean()), "net_r": float(raw.net_r.mean())} if len(raw) else {"n": 0}}
    if s["n"]:
        lt = pd.concat([late[(late.cfg == p["cfg"]) & (late.entry_ts >= pd.Timestamp(p["start"], tz="UTC")) & (late.entry_ts < pd.Timestamp(p["start"], tz="UTC") + pd.DateOffset(months=G.fold_months))] for p in picks])
        d = stats.daily_r(o, first, last)
        s.update(deflated_sharpe=stats.deflated_sharpe(d, np.resize(srs, len(srs) + OLD_TRIALS)), positive_folds=float(np.mean([p["mean_r"] > 0 for p in picks])),
                 breakeven_cost_bps=float(1e4 * o.gross_r.sum() / (1 / o.risk_pct).sum()), one_minute_late=float(lt.net_r.mean()) if len(lt) else None, liquidated_at_50x=float((o.mae_pct >= 1 / 50 - 0.005).mean()), **{f"mean_r_at_{k}x_cost": stress(o, k) for k in (1.5, 2)})
        r["by_symbol"], r["by_regime"], r["by_year"] = ({str(k): {"n": len(x), "mean_r": float(x.net_r.mean())} for k, x in o.groupby(g)} for g in ("symbol", "regime", o.entry_ts.dt.year))
        r["r_sample"] = [round(float(x), 3) for x in o.net_r.sample(min(400, len(o)), random_state=1)]
    r["gates"] = {k: bool(v) for k, v in {"trades": s["n"] >= G.min_trades, "mean R lower bound": s.get("mean_r_lo", -1) > G.min_mean_r_lower95, "profit factor": (s.get("profit_factor") or 0) >= G.min_profit_factor,
                  "deflated Sharpe": s.get("deflated_sharpe", 0) >= G.min_deflated_sharpe, "positive folds": s.get("positive_folds", 0) >= G.min_positive_folds, "1.5x cost": s.get("mean_r_at_1.5x_cost", -1) > 0,
                  "one minute late": (s.get("one_minute_late") or -1) > 0}.items()}
    sc = {c: tstat(x) for c, x in tr.groupby("cfg")}
    fam, mode = name.split("|")
    r["frozen_config"] = max(sc, key=sc.get) if sc else next(M.cfg(*u) for u in M.units() if u[0] == fam and u[1] == mode)
    r["missed"] = miss.get(r["frozen_config"], 0)
    r["configs"] = {c: {"n": len(x), "mean_r": float(x.net_r.mean()), "t": sc[c]} for c, x in tr.groupby("cfg")}
    r["status"] = "CONTROL" if fam in M.BASELINES else "PASSED_HISTORY" if all(r["gates"].values()) else "EXPERIMENTAL" if s.get("mean_r", -1) > 0 else "FAILED"
    return r


def run(root: Path, out: Path):
    """Set ALPHA2_REUSE=1 to judge the trades saved by the last run instead of simulating again."""
    t0 = time.time()
    jobs = [(root / "parquet", s, m, tf) for m in M.TFS for tf in M.TFS[m] for s in SYMBOLS]
    with ProcessPoolExecutor(4) as ex:
        res = list(ex.map(_job, jobs))
    D = {k: pd.concat([r[0][k] for r in res], ignore_index=True) for k in ("gated", "late", "all")}
    for k, v in D.items():
        v.to_parquet(root / f"trades_{k}.parquet")
    miss = pd.concat([pd.Series(r[1]) for r in res]).groupby(level=0).sum().to_dict()
    span = (pd.Timestamp(G.first_test, tz="UTC"), pd.Timestamp(G.dev_end, tz="UTC") - pd.Timedelta("1D"))
    srs = []
    for c in sorted({M.cfg(*u) for u in M.units() if u[0] not in M.BASELINES}):
        d = stats.daily_r(D["gated"][(D["gated"].cfg == c) & (D["gated"].exit_ts >= span[0])], *span)
        srs.append(d.mean() / d.std() if len(d) and d.std() > 0 else 0.0)
    fams = {}
    for name in sorted({f"{u[0]}|{u[1]}" for u in M.units()}):
        fams[name] = judge(name, *(D[k][D[k].family == name] for k in ("gated", "late", "all")), miss, np.array(srs))
        s, a = fams[name]["walk_forward"], fams[name]["all_setups"]
        print(f"{name:26}{fams[name]['status']:13} n {s['n']:6} net {s.get('mean_r', 0):+.3f} [{s.get('mean_r_lo', 0):+.3f},{s.get('mean_r_hi', 0):+.3f}] gross {s.get('gross_r', 0):+.3f} PF {s.get('profit_factor') or 0:.2f} DSR {s.get('deflated_sharpe', 0):.2f}"
              f" late {s.get('one_minute_late') or 0:+.3f} | no cost filter n {a['n']} gross {a.get('gross_r', 0):+.3f} net {a.get('net_r', 0):+.3f}", flush=True)
    rep = {"rules": M.RULES, "created": pd.Timestamp.now("UTC").isoformat(), "data": "Binance USD-M futures 1-minute bars and funding, official archive, checksum-verified", "train_from": SPAN[0], "tested": [G.first_test, "2025-12-31"],
           "trials": len(srs) + OLD_TRIALS, "new_trials": len(srs), "costs": C.__dict__, "gates": G.__dict__, "forward_gates": M.ForwardGates().__dict__, "seconds": round(time.time() - t0), "families": fams}
    out.write_text(json.dumps(rep, indent=1, default=float))
    return D


if __name__ == "__main__":
    root = Path(sys.argv[2])
    fetch(root) if sys.argv[1] == "fetch" else run(root, Path(sys.argv[3]))
