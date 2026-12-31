"""The live signals desk: finds setups on closed 1-minute data, explains them, and follows each one on paper.

It has its own database and connection and holds no reference to the order system, so it cannot trade.
A setup is written down before its outcome exists and is never edited afterwards except by that outcome.
Only those rows count as forward evidence."""
from __future__ import annotations
import asyncio, json, time
from contextlib import aclosing
from pathlib import Path
import numpy as np, pandas as pd
from ..config import Costs, RiskLimits, SYMBOLS
from ..db import DB, LeaseHeld
from ..integrity import check_live_bar
from . import model as M

KEEP = 30 * 1440                       # minutes in memory: enough for the 4-hour averages to settle
LATE_MS = 90_000                       # a setup written down later than this after its candle does not count
STALE_S, MAX_DIVERGENCE_BPS = 15, 100
SCHEMA = """
CREATE TABLE IF NOT EXISTS signals(id TEXT PRIMARY KEY, source TEXT, venue TEXT, rules TEXT, symbol TEXT, mode TEXT, family TEXT, tf TEXT, cfg TEXT, side INTEGER, ts INTEGER, recorded INTEGER,
  counts INTEGER, status TEXT, why TEXT, plan TEXT, context TEXT, result TEXT, closed INTEGER, net_r REAL);
CREATE INDEX IF NOT EXISTS i_sig ON signals(status, symbol); CREATE INDEX IF NOT EXISTS i_sts ON signals(ts);
CREATE TABLE IF NOT EXISTS verdicts(id INTEGER PRIMARY KEY, ts INTEGER, symbol TEXT, mode TEXT, verdict TEXT, reasons TEXT);
"""
M1 = pd.Timedelta("1min")
ms = lambda t: int(t.timestamp() * 1000)


def forward_stats(rows, g=M.ForwardGates()):
    """Mean net R with a 90% range from resampling whole days, so one busy day counts once."""
    n = len(rows)
    out = {"n": n, "needed": g.min_trades, "days": 0, "ready": False}
    if not n:
        return out
    d = pd.DataFrame(rows, columns=["ts", "net_r"])
    day = d.groupby(d.ts // 86_400_000).net_r.agg(["sum", "count"]).to_numpy(float)
    out.update(days=len(day), mean_r=float(d.net_r.mean()), win_rate=float((d.net_r > 0).mean()), total_r=float(d.net_r.sum()))
    if len(day) >= 5:
        b = day[np.random.default_rng(7).integers(0, len(day), (2000, len(day)))].sum(axis=1)
        out["lower"], out["upper"] = (float(x) for x in np.quantile(b[:, 0] / b[:, 1], (.05, .95)))
    out["ready"] = n >= g.min_trades and len(day) >= g.min_days and out.get("lower", -1) > g.min_mean_r_lower95
    return out


def agreement(eng, desk):
    """Compares the desk's minutes with the bot's own 5-minute candles from its separate connection."""
    def check(s):
        a, b = getattr(eng, "bars", {}).get(s), desk.m1.get(s)
        if a is None or b is None or not len(a) or getattr(eng.feed, "v", None) != getattr(desk.feed, "v", None):
            return ""
        t = a.index[-1] + pd.Timedelta("4min")
        if t not in b.index:
            return ""
        d = abs(float(a.close.iloc[-1]) / float(b.close[t]) - 1) * 1e4
        return f"Two connections to the same exchange disagree on the price by {d:.0f} hundredths of a percent" if d > 2 else ""
    return check


class Desk:
    def __init__(self, data_dir, evidence: dict, feed=None, source="live", costs=Costs()):
        Path(data_dir).mkdir(parents=True, exist_ok=True)
        self.db = DB(str(Path(data_dir) / "signals.db"))
        self.db.c.executescript(SCHEMA)
        self.ev, self.feed, self.source, self.costs = evidence, feed, source, costs
        self.units = [(k, v["frozen_config"], v["status"]) for k, v in evidence["families"].items()]
        self.m1, self.F, self.ctx, self.issue, self.good = {}, {}, {}, {}, {}
        self.stage, self.error, self.peer, self.said = "starting", "", None, {}
        self.since = self.db.get("since") or int(time.time() * 1000)
        self.db.put("since", self.since)

    # --- lifecycle
    async def run(self):
        wait = 5.0
        while True:
            try:
                self.db.take_lease()
                await asyncio.to_thread(self.warm)
                self.stage, self.error = "live", ""
                await self._loop()
            except asyncio.CancelledError:
                self.db.drop_lease()
                raise
            except LeaseHeld:
                self.stage, wait = "standby", 5.0
            except Exception as e:                          # no internet, or a bug: say so, wait, start clean
                self.stage, self.error = "retrying", f"{type(e).__name__}: {e}"[:200]
                print(f"Signals desk stopped, trying again in {wait:.0f}s: {e!r}", flush=True)
            await asyncio.sleep(wait)
            wait = min(60, wait * 2)

    def warm(self):
        for s in SYMBOLS:
            self.start(s, self.feed.load(s, KEEP))
            self.db.take_lease(60)

    async def _loop(self):
        last = 0.0
        async with aclosing(self.feed.events()) as events:      # a fault must close the streams before the next start opens new ones
            async for _, s, ts, bar in events:
                if time.time() - last > 8:
                    self.db.take_lease()
                    last = time.time()
                await asyncio.to_thread(self.on_bar, s, ts, bar)

    def start(self, s, m1):
        self.m1[s] = m1[M.COLS]
        holes = int((m1.index.to_series().diff().dropna() != M1).sum())
        self.issue[s], self.good[s] = (f"{holes} gaps in the minute history" if holes else ""), 0
        self.refresh(s, M.MIN)
        self.follow(s)
        if self.source == "live" and not holes:
            self.backfill(s)

    # --- each closed minute
    def on_bar(self, s, ts, bar, wall=None):
        b = self.m1[s]
        if ts <= b.index[-1]:                               # delivered twice: already counted
            return
        gap = ts - b.index[-1] != M1
        prev = b.iloc[-1].copy()
        prev.name = ts - pd.Timedelta("5min")               # the shared check expects 5-minute steps; the minute step is checked here
        bad = check_live_bar(prev, ts, bar)
        if any("price" in x or "OHLC" in x or "volume" in x for x in bad) and not any("5%" in x for x in bad):
            self._mark(s, "; ".join(bad))                   # a corrupt candle never enters the history
            return
        if gap or bad:
            self._mark(s, f"{int((ts - b.index[-1]) / M1) - 1} minutes missing" if gap else "; ".join(bad))
        elif self.issue[s]:
            self.good[s] += 1
            if self.good[s] >= 30 and self._whole(s):
                self.issue[s] = ""
        self.m1[s] = pd.concat([b, pd.DataFrame([bar], index=pd.DatetimeIndex([ts], name=b.index.name))[M.COLS]]).iloc[-KEEP:]
        close = ts + M1
        due = [tf for tf, n in M.MIN.items() if ms(close) % (n * 60_000) == 0]
        self.follow(s)                                      # settle what is running before looking for more
        self.refresh(s, due)
        self.find(s, close, due, wall or int(time.time() * 1000))
        self.log(s)

    def _whole(self, s):
        return bool((self.m1[s].index[-600:].to_series().diff().dropna() == M1).all())

    def _mark(self, s, why):
        self.issue[s], self.good[s] = why, 0

    def refresh(self, s, tfs):
        b = self.m1[s]
        for tf in tfs:
            if tf in ("1h", "4h"):
                self.ctx[s, tf] = M.trend(b, tf)
        for tf in tfs:
            if tf not in ("1h", "4h"):
                self.F[s, tf] = M.build(b.iloc[-max(2200, 700 * M.MIN[tf]):], tf, {t: self.ctx[s, t] for t in ("1h", "4h")})

    def find(self, s, close, due, wall):
        busy = {r["cfg"] for r in self.db.rows("SELECT cfg FROM signals WHERE symbol=? AND status IN ('WAITING','OPEN')", s)}
        for unit, cfg, _ in self.units:
            fam, mode, tf, p = M.parse(cfg)
            f = self.F.get((s, tf))
            if tf not in due or cfg in busy or f is None or not len(f) or f.close_ts.iloc[-1] != close:
                continue
            g = M.signals(f.iloc[-3:], fam, p) if fam == "random_entry" else M.signals(f, fam, p)
            side = int(g.side.iloc[-1])
            if not side:
                continue
            self._record(s, cfg, f.iloc[-1], side, float(g.level.iloc[-1]), wall, self.source, self.issue[s])
        self.db.put(f"seen:{s}", ms(close))
        if ms(close) % 86_400_000 == 0:
            self.db.x("DELETE FROM signals WHERE status='SKIPPED' AND ts<?", ms(close) - 14 * 86_400_000)

    def _record(self, s, cfg, r, side, level, wall, source, issue=""):
        """Write a setup down. The id is made of market, rule and candle, so the same setup can exist only once."""
        fam, mode, tf, _ = M.parse(cfg)
        ts = ms(r.close_ts)
        pl = M.plan(float(r.close), side, level, float(r.atr), mode, tf, self.costs)
        why = f"Data problem: {issue}" if issue else "" if pl["eligible"] else self._poor(pl)
        q, late = self.live(s) if source == "live" else {}, wall - ts
        cx = {**self._reasons(fam, mode, side, r, pl, q), "bid": q.get("bid"), "ask": q.get("ask"), "spread_bps": q.get("spread_bps"), "late_ms": late}
        self.db.x("INSERT OR IGNORE INTO signals VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL)", f"{s}|{cfg}|{ts}", source, getattr(self.feed, "v", None) or self.source, M.RULES, s, mode, fam, tf, cfg, side, ts, wall,
                  int(source == "live" and -2000 <= late <= LATE_MS and not why), "SKIPPED" if why else "WAITING", why, json.dumps(pl), json.dumps(cx, default=float))
        return pl

    def backfill(self, s, hours=24):
        """Setups from the last day that nobody was watching for, worked out afterwards from the real minutes.
        They fill the screen with something true, are labelled as such, and never count as evidence."""
        b = self.m1[s]
        end = ms(b.index[-1] + M1)
        start = max(end - hours * 3_600_000, self.db.get(f"seen:{s}", 0))
        busy = {r["cfg"] for r in self.db.rows("SELECT cfg FROM signals WHERE symbol=? AND status IN ('WAITING','OPEN')", s)}
        t0, o = ms(b.index[0]), [b[k].tolist() for k in ("open", "high", "low", "close")]
        for tf in {M.parse(c)[2] for _, c, _ in self.units}:
            f = M.build(b.iloc[-(hours * 60 + max(2200, 700 * M.MIN[tf])):], tf, {t: self.ctx[s, t] for t in ("1h", "4h")})
            for _, cfg, _ in self.units:
                fam, _, tf2, p = M.parse(cfg)
                if tf2 != tf or cfg in busy or fam in M.BASELINES:
                    continue
                g, free = M.signals(f, fam, p), start + 1
                for i in np.flatnonzero(g.side.to_numpy()):
                    ts = ms(f.close_ts.iloc[i])
                    if ts < free or ts >= end:
                        continue
                    pl = self._record(s, cfg, f.iloc[i], int(g.side.iloc[i]), float(g.level.iloc[i]), int(time.time() * 1000), "backfill")
                    if pl["eligible"]:
                        x = M.play(*o, (ts - t0) // 60_000, len(b), pl)
                        if x["status"] in ("OPEN", "WAITING"):
                            break
                        free = ts + pl["expiry_min"] * 60_000 if x["status"] == "MISSED" else t0 + (x["exit_i"] + 1) * 60_000
        self.db.put(f"seen:{s}", end)
        self.follow(s)

    @staticmethod
    def _poor(p):
        return f"Costs would eat {p['cost_r']:.0%} of the risk (limit {M.MAX_COST_R:.0%}). The stop is only {p['risk_pct']:.2%} away, while a round trip costs about 0.14%"

    def follow(self, s):
        """Replays every open plan over the bars so far. Safe to repeat: the same bars always give the same answer."""
        rows = self.db.rows("SELECT * FROM signals WHERE symbol=? AND status IN ('WAITING','OPEN')", s)
        if not rows:
            return
        b = self.m1[s]
        for r in rows:
            w = b[b.index >= pd.Timestamp(r["ts"], unit="ms", tz="UTC")]
            if not len(w):
                continue
            p = json.loads(r["plan"])
            end = len(w)
            if ms(w.index[0]) != r["ts"] or not (np.diff(w.index[:p["hold_min"] + p["expiry_min"] + 1].as_unit("ms").asi8) == 60_000).all():
                self.db.x("UPDATE signals SET status='VOID', counts=0, why='Minutes are missing, so the outcome is unknown', closed=? WHERE id=?", ms(b.index[-1] + M1), r["id"])
                continue
            x = M.play(*(w[k].tolist() for k in ("open", "high", "low", "close")), 0, end, p)
            t = lambda i: ms(w.index[i])
            if x["status"] == "MISSED":
                self.db.x("UPDATE signals SET status='MISSED', why='Price never opened inside the entry zone in time', closed=? WHERE id=?", r["ts"] + p["expiry_min"] * 60_000, r["id"])
            elif x["status"] in ("OPEN", "CLOSED"):
                x["entry_ts"], x["exit_ts"] = t(x["entry_i"]), t(x["exit_i"]) + 60_000
                rate = self._funding(s) * (x["exit_ts"] // 28_800_000 - (x["entry_ts"] - 1) // 28_800_000) if r["venue"] == "futures" else 0.0
                if x["status"] == "CLOSED":
                    x.update(M.settle(x, p["side"], self.costs, rate))
                self.db.x("UPDATE signals SET status=?, result=?, closed=?, net_r=? WHERE id=?", x["status"], json.dumps(x, default=float), x["exit_ts"] if x["status"] == "CLOSED" else None, x.get("net_r"), r["id"])

    def _funding(self, s):
        return float(getattr(self.feed, "rate", {}).get(s, M.FUNDING_8H))

    # --- reading the market now
    def live(self, s):
        f = self.feed
        b = getattr(f, "book", {}).get(s)
        if not b:
            return {}
        t = list(f.tape[s])
        now = f.clock()
        t = [x for ts, x in t if ts > now - 60_000]
        vol = sum(abs(x) for x in t)
        out = {"bid": b["bid"], "ask": b["ask"], "price": (b["bid"] + b["ask"]) / 2, "spread_bps": (b["ask"] / b["bid"] - 1) * 1e4, "age_s": time.time() - b["wall"], "book_tilt": (b["bid_usd"] - b["ask_usd"]) / (b["bid_usd"] + b["ask_usd"]),
               "tape_usd": vol, "tape_tilt": sum(t) / vol if vol else None, "trades_60s": len(t), "funding": f.rate.get(s)}
        ref = f.ref.get(s)
        if ref and time.time() - ref[1] < 180:
            out["ref_bps"] = (out["price"] / ref[0] - 1) * 1e4
        return out

    def problems(self, s):
        """Reasons not to trust this market's data right now."""
        if self.stage != "live":
            return ["Loading 30 days of 1-minute history" if self.stage == "starting" else "Another copy of the bot is running the desk" if self.stage == "standby" else f"No market data: {self.error}"]
        out, q = [self.issue[s]] if self.issue.get(s) else [], self.live(s)
        if not q:
            out.append("No order book received yet")
        elif q["age_s"] > STALE_S:
            out.append(f"The order book has not updated for {q['age_s']:.0f} seconds")
        old = (self.feed.clock() - ms(self.m1[s].index[-1] + M1)) / 1000
        if old > 80:
            out.append(f"The last closed minute is {old:.0f} seconds old")
        if abs(q.get("ref_bps", 0)) > MAX_DIVERGENCE_BPS:
            out.append(f"Price differs from Coinbase by {q['ref_bps']:.0f} hundredths of a percent")
        if q and q["spread_bps"] > RiskLimits().max_spread_bps:
            out.append(f"The gap between buy and sell price is wide ({q['spread_bps']:.1f} hundredths of a percent)")
        if self.peer and (x := self.peer(s)):
            out.append(x)
        return out

    def _reasons(self, fam, mode, side, r, p, q):
        """Case for and case against, from the same row the signal came from."""
        name = "up" if side > 0 else "down"
        yes, no = [M.FAMILIES.get(fam, M.BASELINES.get(fam))[1]], []
        for k, t in (("t1h", "1-hour"), ("t4h", "4-hour")):
            v = r[k] * side
            (yes if v > 0 else no).append(f"The {t} trend {'points ' + name if v > 0 else 'is flat or mixed' if v == 0 else 'points the other way'}")
        z = r.delta_z * side
        if np.isfinite(z):
            (yes if z > 0.5 else no).append(f"Market orders on the signal candle {'leaned ' + name if z > 0.5 else 'did not clearly lean ' + name if z > -0.5 else 'leaned the other way'} ({z:+.1f} standard deviations)")
        v = (r.close - r.svwap) * side
        (yes if v > 0 else no).append(f"Price is on the {'right' if v > 0 else 'wrong'} side of the session VWAP")
        wall = r.hh60 if side > 0 else r.ll60
        if 0 < (wall - r.close) * side < abs(p["tps"][0] - p["ref"]):
            no.append("The last 60-candle extreme sits before target 1 and may stop the move")
        if r.vol_z < 0:
            no.append("Volume on the signal candle was below average")
        if q.get("book_tilt") is not None and q["book_tilt"] * side < -0.3:
            no.append("The visible order book leans the other way (untested as a signal)")
        w = self.ev["families"][f"{fam}|{mode}"]["walk_forward"]
        if w.get("n"):
            no.append(f"In the 2022 to 2025 test this setup {'lost' if w['mean_r'] < 0 else 'made'} {abs(w['mean_r']):.2f}R per trade after costs, over {w['n']:,} trades")
        no.append(f"Costs take {p['cost_r']:.0%} of the amount risked")
        return {"for": yes, "against": no}

    # --- verdicts
    def forward(self):
        """Live results per setup type. Spot and futures results are never added together."""
        out, v = {}, getattr(self.feed, "v", None) or self.source
        for unit, cfg, status in self.units:
            r = self.db.rows("SELECT ts, net_r FROM signals WHERE cfg=? AND rules=? AND venue=? AND counts=1 AND status='CLOSED'", cfg, M.RULES, v)
            out[unit] = {**forward_stats([(x["ts"], x["net_r"]) for x in r]), "missed": self.db.rows("SELECT count(*) n FROM signals WHERE cfg=? AND rules=? AND venue=? AND counts=1 AND status='MISSED'", cfg, M.RULES, v)[0]["n"]}
        return out

    def proof(self, unit, status, fw):
        return "CONTROL" if status == "CONTROL" else "VALIDATED" if status == "PASSED_HISTORY" and fw["ready"] and self.ev["rules"] == M.RULES else "EXPERIMENTAL" if status in ("PASSED_HISTORY", "EXPERIMENTAL") else "FAILED"

    def verdict(self, s, mode, proofs):
        """NO TRADE unless a validated setup with acceptable costs is waiting on healthy data."""
        bad, why = self.problems(s), []
        rows = self.db.rows("SELECT * FROM signals WHERE symbol=? AND mode=? AND family NOT IN ('random_entry','simple_momentum') AND status IN ('WAITING','OPEN') ORDER BY ts DESC", s, mode)
        good = [r for r in rows if r["status"] == "WAITING" and proofs[f"{r['family']}|{mode}"] == "VALIDATED"]
        if good and not bad:
            return {"verdict": "LONG" if good[0]["side"] > 0 else "SHORT", "reasons": ["A validated setup is waiting for its entry zone"]}
        why += bad
        if not any(v == "VALIDATED" for k, v in proofs.items() if k.endswith(mode)):
            why.append(f"None of the {sum(k.endswith(mode) and v != 'CONTROL' for k, v in proofs.items())} {mode.lower()} setup types has proved it makes money after costs")
        if not bad:
            if not rows:
                f = [self.F[s, tf].iloc[-1] for tf in M.TFS[mode]]
                calm = [x for x in f if M.cost_r(x.close, M.STOP_ATR[1] * x.atr, 0) > M.MAX_COST_R]
                why.append("The market is too quiet: even the widest allowed stop is so close that costs would eat over a third of the risk" if len(calm) == len(f) else "No setup's entry rule is met right now")
            else:
                why.append(f"{len(rows)} unproven setup{'s are' if len(rows) > 1 else ' is'} being followed on paper, only to measure it")
        return {"verdict": "NO TRADE", "reasons": why}

    def proofs(self, fw=None):
        fw = fw or self.forward()
        return {u: self.proof(u, st, fw[u]) for u, _, st in self.units}

    def log(self, s):
        """Decision log: one row whenever the answer or its reasons change."""
        if self.stage != "live":
            return
        pr = self.proofs()
        for mode in M.TFS:
            v = self.verdict(s, mode, pr)
            key = (v["verdict"], tuple("".join(c for c in x if not c.isdigit()) for x in v["reasons"]))
            if self.said.get((s, mode)) != key:
                self.said[s, mode] = key
                self.db.x("INSERT INTO verdicts(ts,symbol,mode,verdict,reasons) VALUES(?,?,?,?,?)", ms(self.m1[s].index[-1] + M1), s, mode, v["verdict"], json.dumps(v["reasons"]))

    # --- views
    def card(self, r, proofs):
        x = {k: r[k] for k in ("id", "symbol", "mode", "family", "tf", "side", "ts", "recorded", "counts", "status", "why", "closed", "net_r", "venue", "source")}
        p = json.loads(r["plan"])
        return {**x, "proof": proofs.get(f"{r['family']}|{r['mode']}", "FAILED"), "plan": p, "context": json.loads(r["context"]), "result": json.loads(r["result"]) if r["result"] else None, "expires": r["ts"] + p["expiry_min"] * 60_000}

    def candle(self, s):
        """The unfinished candle of each timeframe."""
        k, b = getattr(self.feed, "forming", {}).get(s), self.m1[s]
        if not k or k[0] != b.index[-1] + M1:
            return {}
        t, a, out = b.index[-240:].as_unit("s").asi8, b[M.COLS[:5]].iloc[-240:].to_numpy(), {}
        for tf, n in M.MIN.items():
            t0 = int(k[0].timestamp()) // (n * 60) * n * 60
            p = a[t >= t0]
            out[tf] = [t0, float(p[0, 0]) if len(p) else k[1], max([k[2], *p[:, 1]]), min([k[3], *p[:, 2]]), k[4], k[5] + float(p[:, 4].sum())]
        return out

    def snapshot(self):
        fw = self.forward()
        pr = self.proofs(fw)
        mk = []
        for s in SYMBOLS:
            ready = self.stage == "live" and s in self.m1
            row = {"symbol": s, "problems": self.problems(s), "live": self.live(s) if ready else {}, "candles": self.candle(s) if ready else {}, "last_close": ms(self.m1[s].index[-1] + M1) if ready else None,
                   "verdicts": {m: self.verdict(s, m, pr) if ready else {"verdict": "NO TRADE", "reasons": self.problems(s)} for m in M.TFS}}
            if ready:
                f = self.F[s, "5m"].iloc[-1]
                row["trend"] = {"1h": f.t1h, "4h": f.t4h}
                row["vol_rank"], row["atr_pct"] = f.vol_rank, f.atr_pct
            mk.append(row)
        act = self.db.rows("SELECT * FROM signals WHERE status IN ('WAITING','OPEN') AND family NOT IN ('random_entry','simple_momentum') ORDER BY ts DESC")
        return {"available": True, "stage": self.stage, "error": self.error, "feed": getattr(self.feed, "name", self.source), "venue": getattr(self.feed, "v", None), "source": self.source, "wall": int(time.time() * 1000), "since": self.since, "rules": M.RULES,
                "rules_match": self.ev["rules"] == M.RULES, "markets": mk, "setups": [self.card(r, pr) for r in act], "sources": list(self.feed.src.values()) if hasattr(self.feed, "src") else []}

    def candles(self, s, tf):
        b = self.m1[s].iloc[-max(4320, 520 * M.MIN[tf]):]
        f = M.resample(b, tf)
        day = b.index.floor("D")
        vw = b.quote_volume.groupby(day).cumsum() / b.volume.groupby(day).cumsum().replace(0, np.nan)
        whole = day >= day[0] + pd.Timedelta("1D") if b.index[0] != day[0] else np.ones(len(b), bool)       # a half-seen day would give a wrong VWAP
        f["v"], f["e"] = vw.where(whole).reindex(f.index + pd.Timedelta(minutes=M.MIN[tf] - 1)).to_numpy(), M.ema(f.close, 20)
        f = f.iloc[-500:]
        t = f.index.as_unit("s").asi8.tolist()
        return {"symbol": s, "tf": tf, "candles": [[a, *v] for a, v in zip(t, f[M.COLS[:5]].to_numpy().tolist())], "vwap": [[a, v] for a, v in zip(t, f.v.tolist()) if v == v] if tf not in ("1h", "4h") else [], "ema20": [[a, v] for a, v in zip(t, f.e.tolist()) if v == v]}

    def replay(self, sid):
        r = self.db.rows("SELECT * FROM signals WHERE id=?", sid)
        if not r:
            return None
        b, t0 = self.m1.get(r[0]["symbol"]), pd.Timestamp(r[0]["ts"], unit="ms", tz="UTC")
        card = self.card(r[0], self.proofs())
        if b is None or b.index[0] > t0 - pd.Timedelta("1h"):
            return {"card": card, "bars": [], "why": "The minutes around this setup are no longer stored (30 days are kept)"}
        end = pd.Timestamp(card["closed"] or ms(b.index[-1]), unit="ms", tz="UTC") + pd.Timedelta("10min")
        w = b[(b.index >= t0 - pd.Timedelta("90min")) & (b.index < end)]
        return {"card": card, "bars": [[a, *v] for a, v in zip(w.index.as_unit("s").asi8.tolist(), w[M.COLS[:5]].to_numpy().tolist())]}

    def journal(self, symbol="", mode="", status="", limit=100, before=0):
        q, a = "SELECT * FROM signals WHERE family NOT IN ('random_entry','simple_momentum')", []
        for k, v in (("symbol", symbol), ("mode", mode), ("status", status)):
            if v:
                v = v.split(",")
                q, a = q + f" AND {k} IN ({','.join('?' * len(v))})", a + v
        if before:
            q, a = q + " AND ts<?", a + [before]
        pr = self.proofs()
        return [self.card(r, pr) for r in self.db.rows(q + " ORDER BY ts DESC LIMIT ?", *a, min(max(limit, 1), 300))]

    def decisions(self, symbol="", limit=60):
        q, a = ("SELECT * FROM verdicts WHERE symbol=?", [symbol]) if symbol else ("SELECT * FROM verdicts", [])
        return [{**r, "reasons": json.loads(r["reasons"])} for r in self.db.rows(q + " ORDER BY id DESC LIMIT ?", *a, min(max(limit, 1), 300))]
