"""The autonomous loop: bars in, decisions and paper orders out. Every visible state
change is emitted as an event, so the app only animates work that happened."""
from __future__ import annotations
import asyncio, json, math, time
from collections import deque
from dataclasses import asdict
from pathlib import Path
import numpy as np, pandas as pd
from . import adversary, brains, features, integrity, oracle, regime, shield
from .config import Costs, RiskLimits, SYMBOLS, TF_MIN, TREND, VERSION
from .db import DB, LeaseHeld
from .exchange import PaperExchange
from .oms import OMS
from .strategies import BY_NAME

MODES = {"RESEARCH", "OBSERVER", "PAPER"}
LIVE_MODES = {"SUPERVISED_LIVE", "AUTONOMOUS_LIVE"}
KEEP = 120 * 288             # 120 days of 5m bars
TFS = ("1h", "4h")
B5 = pd.Timedelta("5min")


def ms(ts):
    return int(ts.timestamp() * 1000)


class Book:
    """One paper account. `main` takes validated strategies only; `challenger`
    paper-tests experimental ones and never counts towards the main result."""
    def __init__(self, name, allowed, db, data: Path, cash, filters):
        self.name, self.allowed, self.db = name, allowed, db
        self.ex = PaperExchange(str(data / f"exchange_{name}.db"), cash, filters)
        self.oms = OMS(name, db, self.ex)
        self.st = db.get(f"book:{name}") or {"day": "", "week": "", "day_start": cash, "week_start": cash, "peak": cash, "losses": 0, "cooldown": 0, "entries": []}

    def save(self):
        self.db.put(f"book:{self.name}", self.st)

    def roll(self, now_ms):
        t, e = pd.Timestamp(now_ms, unit="ms", tz="UTC"), self.ex.equity()
        d, w = str(t.date()), f"{t.isocalendar().year}-{t.isocalendar().week}"
        if d != self.st["day"]:
            self.st.update(day=d, day_start=e)
        if w != self.st["week"]:
            self.st.update(week=w, week_start=e)
        self.st["peak"] = max(self.st["peak"], e)
        self.st["entries"] = [x for x in self.st["entries"] if x > now_ms - 3_600_000]
        self.save()

    def account(self, killed) -> shield.Account:
        pos = [{"symbol": t["symbol"], "side": t["side"], "notional": t["qty"] * t["entry"],
                "risk": max(0.0, (t["entry"] - t["stop"]) * t["side"]) * t["qty"]} for t in self.oms.open_trades()]
        s = self.st
        return shield.Account(self.ex.equity(), s["day_start"], s["week_start"], s["peak"], pos, s["losses"], s["cooldown"], len(s["entries"]), killed, self.oms.blocked)


class Engine:
    def __init__(self, data_dir, registry: dict, oracle_model: dict | None, feed, cash=10_000.0, events: list | None = None):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db = DB(str(self.dir / "alpha2.db"))
        self.reg, self.oracle, self.feed, self.events = registry, oracle_model, feed, events or []
        self.filters = dict(shield.ASSUMED)
        self.costs = Costs()
        self.limits = RiskLimits(**(self.db.get("limits") or {}))
        self.books = [Book("main", {"VALIDATED"}, self.db, self.dir, cash, self.filters),
                      Book("challenger", {"EXPERIMENTAL"}, self.db, self.dir, cash, self.filters)]
        self.mode = self.db.get("mode", "PAPER")
        self.running, self.killed = self.db.get("running", True), self.db.get("killed", False)
        self.bars, self.funding, self.metrics = {}, {}, {}
        self.F, self.scores, self.regime, self.fc = {}, {}, {}, {}
        self.quality = {s: {"ok": False, "issue": "no data yet", "good": 0} for s in SYMBOLS}
        self.quote, self.pending = {}, {}
        self.now, self.last_eval = 0, 0
        self.log = deque(maxlen=300)
        self.forming: dict = {}                     # unfinished 5m candle per market, shown on the chart, never analysed
        self.retry_s, self.start_error = 3.0, ""
        self.stage, self.counts = "starting", {"bars": 0, "evaluations": 0, "candidates": 0, "approved": 0, "rejected": 0, "waiting": 0}
        self.lat = deque(maxlen=200)
        self.tradable = self._strategies()

    def _strategies(self):
        out = []
        for name, f in self.reg["families"].items():
            if name in BY_NAME and f["status"] in ("VALIDATED", "EXPERIMENTAL"):
                _, p, tf = f["frozen_config"].split("|")
                p = {"True": True, "False": False}.get(p) if p in ("True", "False") else float(p)
                if isinstance(p, float) and p == int(p):
                    p = int(p)
                out.append({"name": name, "param": p, "tf": tf, "status": f["status"], "info": f})
        return out

    # --- events
    def emit(self, kind, text, **kw):
        e = {"ts": self.now or int(time.time() * 1000), "wall": int(time.time() * 1000), "kind": kind, "text": text, **kw}
        self.log.append(e)

    def set_stage(self, stage, text, **kw):
        self.stage = stage
        self.emit(stage, text, stage=stage, **kw)

    # --- lifecycle
    def warm(self):
        """Load history, then reconcile with the exchange before any entry is possible."""
        self.db.take_lease()
        seen = self.db.get("seen", 0)
        if seen and self.feed.kind == "replay":
            self.feed.resume(pd.Timestamp(seen, unit="ms", tz="UTC"))
        for s in SYMBOLS:
            b, f, m = self.feed.history(s, KEEP)
            self.bars[s], self.funding[s], self.metrics[s] = b, f, m
            a = integrity.audit_bars(b)
            ok = a["missing_bars"] == 0 and a["bad_ohlc"] == 0
            self.quality[s] = {"ok": ok, "issue": "" if ok else f"{a['missing_bars']} missing bars in warm-up", "good": 0}
            px = float(b.close.iloc[-1])
            self._quote(s, px * (1 - 5e-5), px * (1 + 5e-5), ms(b.index[-1] + B5), assumed=True)
        flt = self.feed.filters()
        if flt:
            self.filters.update(flt)
        self.now = max(self.now, max(ms(b.index[-1] + B5) for b in self.bars.values()))
        for bk in self.books:
            if seen:
                self._catch_up(bk, seen)
            bk.oms.now = self.now
            issues = bk.oms.reconcile()
            bk.roll(self.now)
            self.emit("reconcile", f"{bk.name}: " + ("; ".join(issues) if issues else "local state matches the exchange"))
        for s in SYMBOLS:
            self.refresh(s, TFS)
        self.set_stage("scanning", f"Watching {len(SYMBOLS)} markets from {self.feed.name}")

    def _catch_up(self, bk, seen):
        """Resting stops and targets keep working on an exchange while the bot is down,
        so the paper exchange plays the missed bars before the bot looks at it."""
        t0 = pd.Timestamp(seen, unit="ms", tz="UTC")
        for p in bk.ex.positions():
            s = p["symbol"]
            miss = self.bars[s][self.bars[s].index >= t0]
            for ts, b in miss.iterrows():
                bk.ex.on_range(s, b.open, b.high, b.low, ms(ts + B5))
            f = self.funding[s]
            for ts, r in f[(f.index > t0) & (f.index <= pd.Timestamp(self.now, unit="ms", tz="UTC"))].iterrows():
                bk.ex.on_funding(s, float(r.last_funding_rate), float(self.bars[s].close.iloc[-1]))

    async def run(self):
        while True:                                 # after a crash the old lease lapses within 30 seconds
            try:
                self.db.take_lease()
                break
            except LeaseHeld:
                self.stage = "standby"
                await asyncio.sleep(self.retry_s)
        wait = 5.0
        while True:
            try:
                await asyncio.to_thread(self.warm)      # history download must not freeze the app
                break
            except Exception as e:                      # no internet, exchange down: keep trying and say why
                self.stage, self.start_error = "retrying", str(e)[:200]
                print(f"Start failed, trying again in {wait:.0f}s: {e!r}", flush=True)
                await asyncio.sleep(wait)
                wait = min(60, wait * 2)
        self.start_error = ""
        last = time.time()
        async for ev in self.feed.events():
            if time.time() - last > 8:
                self.db.take_lease()
                last = time.time()
            try:
                self.handle(ev)
            except Exception as e:                      # fail safe: stop entries, keep protection, stay alive
                self.db.incident(self.now, "engine_error", "high", repr(e))
                for bk in self.books:
                    bk.oms.block("Engine error; entries stopped until restart")
                self.emit("incident", f"Engine error: {e!r}")
            await asyncio.sleep(0)

    def handle(self, ev):
        k = ev[0]
        if k == "bar":
            self.on_bar(*ev[1:])
        elif k == "quote":
            _, s, bid, ask, ts, kw = ev
            self._quote(s, bid, ask, ts, **kw)
        elif k == "range":
            self.on_range(*ev[1:])
        elif k == "funding":
            self.on_funding(*ev[1:])
        elif k == "metrics":
            _, s, df = ev
            self.metrics[s] = pd.concat([self.metrics[s], df[~df.index.isin(self.metrics[s].index)]]).iloc[-KEEP:]
        elif k == "evaluate":
            self.evaluate(ev[1])
        elif k == "forming":
            self.forming[ev[1]] = ev[2:]
        elif k == "bad":
            self.mark_bad(ev[1], ev[2])

    # --- data in
    def _quote(self, s, bid, ask, ts, bids=None, asks=None, assumed=False):
        self.quote[s] = {"bid": bid, "ask": ask, "ts": ts, "wall": time.time(), "bids": bids, "asks": asks, "assumed": assumed}
        self.now = max(self.now, ts)
        for bk in self.books:
            bk.ex.on_quote(s, bid, ask, ts, bids, asks)

    def on_range(self, s, o, h, l, ts):
        self.now = max(self.now, ts)
        for bk in self.books:
            bk.oms.now = self.now
            had = [t for t in bk.oms.open_trades() if t["symbol"] == s]
            if had:
                bk.ex.on_range(s, o, h, l, ts)
                for t in had:
                    self._after(bk, t)

    def _after(self, bk, t):
        hit = t["hit"]
        if bk.oms.sync(t):
            if t["net"] <= 0:
                bk.st["losses"] += 1
                if bk.st["losses"] >= self.limits.consecutive_losses:
                    bk.st.update(losses=0, cooldown=self.now + self.limits.cooldown_minutes * 60_000)
                    self.emit("risk", f"{bk.name}: cooling down after {self.limits.consecutive_losses} losses in a row")
            else:
                bk.st["losses"] = 0
            bk.save()
            self.set_stage("learning", f"{bk.name}: closed {t['symbol']} {t['strategy']} at {t['net_r']:+.2f}R ({t['reason']})", symbol=t["symbol"])
        elif t["hit"] > hit:
            self.emit("position", f"{bk.name}: {t['symbol']} target {t['hit']} filled")

    def on_funding(self, s, ts, rate):
        self.funding[s] = pd.concat([self.funding[s], pd.DataFrame({"last_funding_rate": [rate]}, index=[ts])])
        self.funding[s] = self.funding[s][~self.funding[s].index.duplicated(keep="last")]
        px = float(self.bars[s].close.iloc[-1])
        for bk in self.books:
            for t in bk.oms.open_trades():
                if t["symbol"] == s:
                    bk.ex.on_funding(s, rate, px)
                    t["funding"] = t.get("funding", 0.0) + t["side"] * t["qty"] * px * rate
                    bk.oms._save(t)

    def mark_bad(self, s, why):
        if self.quality[s]["ok"]:
            self.db.incident(self.now, "data_quality", "high", f"{s}: {why}")
            self.emit("incident", f"{s}: {why}. Entries paused", symbol=s)
        self.quality[s] = {"ok": False, "issue": why, "good": 0}

    def on_bar(self, s, ts, bar, step_exchange=True):
        b = self.bars[s]
        if ts <= b.index[-1]:
            return
        self.now = max(self.now, ms(ts + B5))
        prev = b.iloc[-1]
        issues = integrity.check_live_bar(prev, ts, bar)
        if any("price" in i or "OHLC" in i or "volume" in i for i in issues) and not any("gap" in i or "5%" in i for i in issues):
            self.mark_bad(s, "; ".join(issues))
            return                                          # corrupt bar: never enters the history
        if issues:
            self.mark_bad(s, "; ".join(issues))
        q = self.quality[s]
        if not issues and not q["ok"]:
            q["good"] += 1
            if q["good"] >= 6:                              # half an hour of clean bars before resuming
                q.update(ok=True, issue="")
                self.emit("data", f"{s}: data is clean again", symbol=s)
        move = abs(math.log(bar["close"] / prev.close))
        vol = float(np.log(b.close.iloc[-289:]).diff().std())
        if move > max(8 * vol, 0.02):
            self.mark_bad(s, f"shock: {move:.1%} in five minutes")
        self.bars[s] = pd.concat([b, pd.DataFrame([bar], index=pd.DatetimeIndex([ts], name=b.index.name))[b.columns]]).iloc[-KEEP:]
        self.counts["bars"] += 1
        if step_exchange:
            self.on_range(s, bar["open"], bar["high"], bar["low"], ms(ts + B5))
        for bk in self.books:
            bk.oms.now = self.now
            for t in bk.oms.open_trades():
                if t["symbol"] == s and t["opened"] < self.now:
                    old = t["stop"]
                    bk.oms.manage(t, bar["high"], bar["low"])
                    if t["status"] == "CLOSED":
                        self._after(bk, t)
                    elif t["stop"] != old:
                        self.set_stage("managing", f"{bk.name}: {s} stop tightened to {t['stop']:g}", symbol=s)

    # --- analysis
    def refresh(self, s, tfs):
        for tf in tfs:
            f = features.build(self.bars[s], tf, self.funding[s], self.metrics[s])
            self.F[s, tf] = f
            self.regime[s, tf] = regime.classify(f)
        self.scores[s] = brains.scores(self.F[s, "1h"])
        if self.oracle:
            self.fc[s] = oracle.forecast(self.oracle, self.bars[s].close, self.scores[s].iloc[-1])

    def near_event(self):
        for e in self.events:
            t = ms(pd.Timestamp(e["time_utc"]))
            if -2 * 3_600_000 <= t - self.now <= 4 * 3_600_000:
                return e["name"]
        return ""

    def evaluate(self, ts):
        """Runs once after every 5m close. Timeframes are analysed when their bar closes."""
        t0 = time.perf_counter()
        self.last_eval = self.now
        self.db.put("seen", self.now)
        now = pd.Timestamp(self.now, unit="ms", tz="UTC")
        due = [tf for tf in TFS if ts.timestamp() % (TF_MIN[tf] * 60) == 0]
        if due:
            self.set_stage("processing", f"Recomputing {', '.join(due)} structure, flow and derivatives for {len(SYMBOLS)} markets")
            for s in SYMBOLS:
                self.refresh(s, due if "1h" in due else [*due, "1h"])
                self._score_forecasts(s)
            self.counts["evaluations"] += 1
        for bk in self.books:
            bk.roll(self.now)
            if ts.minute == 0:
                self.db.x("INSERT OR REPLACE INTO equity VALUES(?,?,?)", self.now, bk.name, bk.ex.equity())
        if self.mode != "RESEARCH":
            for tf in due:
                self._find(tf, ts)
            self._review()
        if due:
            self.lat.append((time.perf_counter() - t0) * 1000)
            self.set_stage("scanning", f"Waiting for the next close. {len(self.pending)} setups pending")

    def _score_forecasts(self, s):
        px = self.bars[s].close
        for r in self.db.rows("SELECT * FROM forecasts WHERE symbol=? AND outcome IS NULL AND ts+horizon*60000<=?", s, self.now):
            t = pd.Timestamp(r["ts"] + r["horizon"] * 60000, unit="ms", tz="UTC") - B5
            if t in px.index:
                self.db.x("UPDATE forecasts SET outcome=? WHERE ts=? AND symbol=? AND horizon=?", float(px[t]), r["ts"], s, r["horizon"])
        for f in self.fc.get(s, []):
            if f["minutes"] in (60, 240, 1440):
                self.db.x("INSERT OR IGNORE INTO forecasts VALUES(?,?,?,?,?,NULL)", self.now, s, f["minutes"], f["price"], json.dumps(f))

    def _find(self, tf, ts):
        n = sum(st["tf"] == tf for st in self.tradable)
        if not n:
            return
        self.set_stage("evaluating", f"Testing {n} strategies on closed {tf} bars")
        for st in self.tradable:
            if st["tf"] != tf:
                continue
            fam = BY_NAME[st["name"]]
            for s in SYMBOLS:
                f = self.F[s, tf]
                if f.close_ts.iloc[-1] != ts:                # incomplete bar: no signal
                    continue
                side = int(fam.fn(f, st["param"]).iloc[-1])
                if side:
                    self.counts["candidates"] += 1
                    self.pending[s, st["name"]] = {"st": st, "fam": fam, "symbol": s, "side": side, "signal_ts": ms(ts), "price": float(f.close.iloc[-1]),
                                                   "atr": float(f.atr.iloc[-1]), "expiry": ms(ts) + TF_MIN[tf] * 60_000 // 4, "last": None}
                    self.emit("candidate", f"{st['name']} signals {'long' if side > 0 else 'short'} {s} on {tf}", symbol=s)

    def ev(self, st, entry, risk):
        """Expected R from walk-forward history, with fees re-priced for this stop distance."""
        w = st["info"]["walk_forward"]
        cost = 2 * (self.costs.taker + self.costs.slippage) * entry / risk
        adj = w["cost_r"] - cost
        n, p = w["n"], w["win_rate"]
        z = 1.645
        c, d = (p + z * z / 2 / n) / (1 + z * z / n), z * math.sqrt(p * (1 - p) / n + z * z / 4 / n / n) / (1 + z * z / n)
        return {"mean_r": w["mean_r"] + adj, "lower_r": w["mean_r_lo"] + adj, "upper_r": w["mean_r_hi"] + adj, "cost_r": cost,
                "win_rate": p, "win_lo": c - d, "win_hi": c + d, "sample": n}

    def _review(self):
        cands = []
        for key, c in list(self.pending.items()):
            q, st = self.quote[c["symbol"]], c["st"]
            entry = q["ask"] if c["side"] > 0 else q["bid"]
            risk = c["fam"].exit.stop_atr * c["atr"]
            c["ev"], c["entry"], c["risk"] = self.ev(st, entry, risk), entry, risk
            cands.append((key, c))
        cands.sort(key=lambda kc: -kc[1]["ev"]["lower_r"])       # strongest evidence goes first
        for key, c in cands:
            for bk in self.books:
                if c["st"]["status"] in bk.allowed or bk.name == "main":
                    self._decide(bk, c)
            if self.now >= c["expiry"] or c.get("done"):
                self.pending.pop(key, None)

    def _ood(self, r):
        lim = {"delta_z": 6, "vol_z": 6, "bb_z": 4.2, "funding_z": 9, "oi_z": 12}
        return [k for k, v in lim.items() if math.isfinite(r[k]) and abs(r[k]) > v]

    def _decide(self, bk, c):
        s, st, side, entry, risk = c["symbol"], c["st"], c["side"], c["entry"], c["risk"]
        if bk.name in c.get("closed", set()):
            return
        tf, q = st["tf"], self.quote[s]
        row, htf = self.F[s, tf].iloc[-1], self.F[s, "4h"].iloc[-1] if tf != "4h" else None
        rg = self.regime[s, tf].iloc[-1]
        ex = c["fam"].exit
        plan = {"symbol": s, "strategy": st["name"], "status": st["status"], "timeframe": tf, "side": side, "signal_ts": c["signal_ts"], "signal_price": c["price"],
                "entry": entry, "stop": entry - side * risk, "targets": [entry + side * r * risk for r in ex.tps_r], "atr": c["atr"], "exit": asdict(ex), "ev": c["ev"],
                "style": "trend" if ex is TREND else "revert", "regime": rg, "regime_stats": st["info"]["by_regime"].get(rg),
                "expires": c["signal_ts"] + ex.max_bars * TF_MIN[tf] * 60_000, "signal_expiry": c["expiry"], "max_hold_hours": ex.max_bars * TF_MIN[tf] / 60,
                "net_rr": [r - c["ev"]["cost_r"] for r in ex.tps_r]}
        same = sum(t["side"] == side for t in bk.oms.open_trades())
        rv = adversary.review(plan, row, htf, {"book": bk.name, "event": self.near_event(), "ood": self._ood(row), "regime": rg, "htf": "4h", "same_side": same})
        mkt = shield.Market(q["bid"], q["ask"], self.feed.age(q), float(row.vol_rank), self._slip_bps(q, side, bk.ex.equity()), self.quality[s]["ok"])
        rk = shield.check(s, side, entry, plan["stop"], bk.account(self.killed), mkt, self.limits, self.filters[s], self.costs, self.now)
        if not self.running:
            rk.approved = False
            rk.reasons.append("Bot is paused")
        if self.mode == "OBSERVER":
            rk.approved = False
            rk.reasons.append("Observer mode records decisions without trading")
        verdict = rv["verdict"]
        if verdict == "APPROVE" and not rk.approved:
            verdict = "REJECT"
        if verdict == "WAIT" and self.now >= c["expiry"]:
            verdict = "REJECT"
            rv["fatal"].append("Signal expired while waiting")
        why = "; ".join(rv["fatal"] + ([] if verdict == "APPROVE" else rk.reasons) + (rv["caution"] if verdict != "REJECT" or not rv["fatal"] else [])) or "All checks passed"
        if verdict == "WAIT" and c.get("waited"):
            return
        self.set_stage("reviewing", f"{bk.name}: arguing against {st['name']} on {s}", symbol=s)
        body = {**plan, "review": rv, "risk": {k: v for k, v in rk.__dict__.items()}, "hh50": float(row.hh50), "ll50": float(row.ll50), "structure": int(row.structure)}
        cur = self.db.x("INSERT INTO decisions(ts,book,symbol,strategy,side,verdict,reason,body) VALUES(?,?,?,?,?,?,?,?)", self.now, bk.name, s, st["name"], side, verdict, why,
                        json.dumps(body, default=float))
        plan["decision_id"] = cur.lastrowid
        self.emit("decision", f"{bk.name}: {verdict} {'long' if side > 0 else 'short'} {s} ({st['name']}). {why}", symbol=s, verdict=verdict)
        if verdict == "WAIT":
            self.counts["waiting"] += 1
            c["waited"] = True
            return
        c.setdefault("closed", set()).add(bk.name)
        if verdict == "REJECT":
            self.counts["rejected"] += 1
            return
        self.set_stage("executing", f"{bk.name}: sending order for {s}", symbol=s)
        t = bk.oms.open_trade(plan, rk)
        if t:
            self.counts["approved"] += 1
            bk.st["entries"].append(self.now)
            bk.save()
            self.set_stage("managing", f"{bk.name}: {'long' if side > 0 else 'short'} {t['qty']:g} {s} at {t['entry']:,.2f}, stop {t['stop']:,.2f} confirmed", symbol=s)
        else:
            self.emit("incident", f"{bk.name}: entry for {s} did not complete. {bk.oms.blocked}")

    def _slip_bps(self, q, side, equity):
        book = q["asks"] if side > 0 else q["bids"]
        if not book:
            return self.costs.slippage * 1e4
        need, mid = equity * 0.5, (q["bid"] + q["ask"]) / 2     # price impact of half the account
        cost = got = 0.0
        for px, size in book:
            t = min(size, (need - cost) / px)
            cost += t * px
            got += t
            if cost >= need * 0.999:
                break
        if cost < need * 0.999:
            return 999.0
        return abs(cost / got / mid - 1) * 1e4

    # --- controls
    def control(self, action, actor="user"):
        self.db.audit(actor, f"control:{action}")
        if action == "start":
            if self.killed:
                raise ValueError("Reset the emergency stop first")
            self.running = True
        elif action == "pause":
            self.running = False
        elif action == "kill":
            self.killed, self.running = True, False
            self.db.put("killed", True)                          # persisted before anything can fail
            self.db.put("running", False)
            self.pending.clear()
            for bk in self.books:
                bk.oms.now = self.now
                for t in bk.oms.open_trades():
                    bk.oms.close(t, "emergency_stop")
                    self._after(bk, t)
                for x in bk.ex.open_orders():
                    bk.oms.cancel(x["cid"])
            self.db.incident(self.now, "emergency_stop", "critical", f"Pressed by {actor}. All positions closed")
        elif action == "reset":
            for bk in self.books:
                bk.oms.now = self.now
                bk.oms.reconcile()
                bk.st["peak"] = bk.ex.equity()          # daily, weekly and cooldown limits stay in force
                bk.save()
            self.killed = False
        else:
            raise ValueError("unknown action")
        self.db.put("killed", self.killed)
        self.db.put("running", self.running)
        self.emit("control", {"start": "Bot started", "pause": "Bot paused. Open positions stay protected", "kill": "EMERGENCY STOP: positions closed, entries locked",
                              "reset": "Emergency stop cleared and drawdown baseline reset. Press start to resume"}[action])

    def set_mode(self, mode):
        if mode in LIVE_MODES:
            raise PermissionError("Live trading is not built into this version, and no strategy has passed validation")
        if mode not in MODES:
            raise ValueError("unknown mode")
        self.mode = mode
        self.db.put("mode", mode)
        self.db.audit("user", "mode", mode)
        self.emit("control", f"Mode set to {mode}")

    def set_limits(self, ch):
        self.limits = shield.tighten(self.limits, ch)
        self.db.put("limits", self.limits.dict())
        self.db.audit("user", "limits", ch)

    # --- views
    def live_candles(self, s):
        """The unfinished candle of each timeframe, built from closed 5m bars plus the one still forming."""
        b, (ts, k) = self.bars[s], self.forming.get(s, (None, None))
        if ts is None or ts != b.index[-1] + B5:
            return {}
        t, a, out = b.index[-48:].as_unit("s").asi8, b[["open", "high", "low", "close", "volume"]].iloc[-48:].to_numpy(), {}
        for tf, m in TF_MIN.items():
            t0 = int(ts.timestamp()) // (m * 60) * (m * 60)
            p = a[t >= t0]
            out[tf] = [t0, float(p[0, 0]) if len(p) else k[0], max([k[1], *p[:, 1]]), min([k[2], *p[:, 2]]), k[3], k[4] + float(p[:, 4].sum())]
        return out

    def engines(self, s):
        """Every engine, its reading, and the weight its history has earned."""
        r, sc, ic = self.F[s, "1h"].iloc[-1], self.scores[s].iloc[-1], self.reg["brain_ic"]
        ev, out, num = brains.evidence(r), [], 0.0
        tot = sum(ic[k]["weight"] for k in brains.SCORERS)
        for k in brains.SCORERS:
            v = float(sc[k]) if math.isfinite(sc[k]) else None
            w = ic[k]["weight"] / tot if tot else 0.0
            num += (v or 0) * w
            out.append({"id": k, "name": brains.TITLES[k], "score": v, "weight": w, "ic": ic[k]["24h"]["ic"], "ic_t": ic[k]["24h"]["t"], "evidence": ev[k]})
        rg = self.regime[s, "1h"].iloc[-1]
        q = self.quality[s]
        sup = [st["name"].replace("_", " ") for st in self.tradable if (self.reg["families"][st["name"]]["by_regime"].get(rg) or {}).get("mean_r", 0) > 0]
        main = self.books[0]
        ops = [{"id": "adaptation", "name": "Market Adaptation", "state": rg, "evidence": [f"ADX {r.adx:.0f}, volatility rank {r.vol_rank:.0%}, band width rank {r.width_rank:.0%}",
                f"Strategies that were positive in this regime: {', '.join(sup) or 'none'}"]},
               {"id": "protection", "name": "Capital Protection", "state": "blocking" if shield.account_blocks(main.account(self.killed), self.limits, self.now) else "clear",
                "evidence": shield.account_blocks(main.account(self.killed), self.limits, self.now) or ["No account-level limit is active"]},
               {"id": "integrity", "name": "Data Integrity", "state": "ok" if q["ok"] else "fault", "evidence": [q["issue"] or f"Last bar {self.bars[s].index[-1]:%d %b %H:%M} UTC, no gaps"]},
               {"id": "macro", "name": "Macro Calendar", "state": self.near_event() or "clear", "evidence": [f"Next: {e['name']} {e['time_utc']}" for e in self.events if ms(pd.Timestamp(e["time_utc"])) > self.now][:2] or ["No scheduled event loaded"]},
               {"id": "learning", "name": "Learning", "state": "measuring", "evidence": self._calibration()}]
        d = [e["score"] for e in out if e["score"] is not None]
        return {"symbol": s, "verdict": num, "active_weight": any(e["weight"] > 0 and e["score"] is not None for e in out), "disagreement": float(np.std(d)) if d else 0.0, "analysts": out, "operations": ops}

    def _calibration(self):
        r = self.db.rows("SELECT horizon, body, outcome FROM forecasts WHERE outcome IS NOT NULL")
        if not r:
            return ["No forecast has matured yet"]
        o = []
        for h in (60, 240, 1440):
            x = [(json.loads(a["body"])["quantiles"], a["outcome"]) for a in r if a["horizon"] == h]
            if x:
                o.append(f"{h // 60}h forecasts: {np.mean([q['0.1'] <= v <= q['0.9'] for q, v in x]):.0%} of {len(x)} landed in the 80% range")
        return o

    def snapshot(self):
        bks = {}
        for bk in self.books:
            e = bk.ex.equity()
            pos = []
            for t in bk.oms.open_trades():
                q = self.quote[t["symbol"]]
                mk = q["bid"] if t["side"] > 0 else q["ask"]
                pos.append({**{k: t.get(k) for k in ("id", "symbol", "strategy", "side", "qty", "entry", "stop", "initial_stop", "tps", "opened", "expires", "liquidation", "max_risk_usd", "hit", "log", "regime")},
                            "mark": mk, "upnl": (mk - t["entry"]) * t["side"] * t["qty"], "r": (mk - t["entry"]) * t["side"] / t["risk"], "notional": mk * t["qty"], "margin": mk * t["qty"] / self.limits.max_leverage,
                            "stop_verified": any(x["type"] == "STOP_MARKET" for x in bk.ex.open_orders(t["symbol"]))})
            cl = self.db.rows("SELECT body FROM trades WHERE book=? AND status='CLOSED'", bk.name)
            rs = [json.loads(r["body"])["net_r"] for r in cl]
            a = bk.account(self.killed)
            bks[bk.name] = {"equity": e, "cash": bk.ex.cash(), "initial": bk.ex.c.execute("SELECT v FROM a WHERE k='initial'").fetchone()["v"], "day_pnl": e - bk.st["day_start"], "week_pnl": e - bk.st["week_start"],
                            "drawdown": e / bk.st["peak"] - 1, "positions": pos, "blocks": shield.account_blocks(a, self.limits, self.now), "closed": len(rs), "mean_r": float(np.mean(rs)) if rs else None,
                            "wins": sum(r > 0 for r in rs), "open_risk": sum(p["risk"] for p in a.positions), "exposure": sum(p["notional"] for p in a.positions), "consecutive_losses": bk.st["losses"], "cooldown_until": bk.st["cooldown"]}
        mk = []
        for s in SYMBOLS:
            b, q, r = self.bars[s], self.quote[s], self.F[s, "1h"].iloc[-1]
            mk.append({"symbol": s, "bid": q["bid"], "ask": q["ask"], "price": (q["bid"] + q["ask"]) / 2, "spread_bps": (q["ask"] / q["bid"] - 1) * 1e4, "quote_assumed": q["assumed"], "candles": self.live_candles(s), "age_s": self.feed.age(q),
                       "change_24h": float(b.close.iloc[-1] / b.close.iloc[-289] - 1), "volume_24h": float(b.quote_volume.iloc[-288:].sum()), "regime": self.regime[s, "1h"].iloc[-1], "regime_4h": self.regime[s, "4h"].iloc[-1],
                       "vol_rank": float(r.vol_rank), "atr_pct": float(r.atr_pct), "quality": self.quality[s], "spark": [float(x) for x in b.close.iloc[-288::6]],
                       "cost_r": 2 * (self.costs.taker + self.costs.slippage) / (2 * float(self.F[s, "4h"].atr_pct.iloc[-1])), "filters": asdict(self.filters[s])})
        mk.sort(key=lambda m: (not m["quality"]["ok"], m["cost_r"]))
        return {"version": VERSION, "now": self.now, "wall": int(time.time() * 1000), "mode": self.mode, "running": self.running, "killed": self.killed, "stage": self.stage, "books": bks, "markets": mk, "counts": self.counts,
                "pending": [{"symbol": k[0], "strategy": k[1], "side": c["side"], "expiry": c["expiry"]} for k, c in self.pending.items()],
                "strategies": {st: sum(f["status"] == st for f in self.reg["families"].values()) for st in ("VALIDATED", "EXPERIMENTAL", "RETIRED")},
                "limits": self.limits.dict(), "ceilings": RiskLimits.CEILING, "feed": self.feed.status(), "cycle_ms": float(np.median(self.lat)) if self.lat else None, "event": self.near_event(), "log": list(self.log)[-60:]}
