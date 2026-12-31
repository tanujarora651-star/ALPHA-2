"""Order manager: persistent state machine, protective orders, reconciliation."""
from __future__ import annotations
import hashlib, json
from .config import Exit
from .db import DB
from .exchange import ExchangeReject, ExchangeTimeout
from .position import Position

NEXT = {"NEW": {"SUBMITTED"}, "SUBMITTED": {"ACK", "FILLED", "PARTIAL", "REJECTED", "UNKNOWN", "CANCELED"},
        "UNKNOWN": {"SUBMITTED", "ACK", "FILLED", "PARTIAL", "REJECTED", "CANCELED"}, "ACK": {"FILLED", "PARTIAL", "CANCELED", "UNKNOWN"},
        "PARTIAL": {"FILLED", "CANCELED"}, "FILLED": set(), "REJECTED": set(), "CANCELED": set()}
MAP = {"NEW": "ACK", "PARTIALLY_FILLED": "PARTIAL", "FILLED": "FILLED", "CANCELED": "CANCELED"}


class IllegalTransition(RuntimeError):
    pass


def client_id(*parts) -> str:
    """Deterministic: the same intent always gets the same id, so a retry cannot double an order."""
    return "a2-" + hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:28]


class OMS:
    def __init__(self, book: str, db: DB, ex):
        self.book, self.db, self.ex = book, db, ex
        self.blocked = "Waiting for reconciliation"        # no entries until reconcile() succeeds
        self.now = 0

    # --- state machine
    def _state(self, cid, new, note="", **f):
        old = self.db.rows("SELECT state FROM orders WHERE cid=?", cid)[0]["state"]
        if old == new:
            return
        if new not in NEXT[old]:
            raise IllegalTransition(f"{cid}: {old} -> {new}")
        self.db.x("UPDATE orders SET state=?, filled=?, avg=?, updated=? WHERE cid=?", new, f.get("filled", 0), f.get("avg", 0), self.now, cid)
        self.db.x("INSERT INTO order_events(cid,ts,old,new,note) VALUES(?,?,?,?,?)", cid, self.now, old, new, note)

    def _apply(self, cid, x):
        st = MAP.get(x["status"], "PARTIAL" if x["filled"] else "CANCELED")
        self._state(cid, st, f"exchange: {x['status']}", filled=x["filled"], avg=x["avg"])
        return x

    def _resolve(self, cid, send):
        """After a timeout: ask the exchange. Resend (same id) only once it says the order is absent."""
        for _ in range(3):
            try:
                x = self.ex.get_order(cid)
                if x is None:
                    self._state(cid, "SUBMITTED", "not on exchange; resending with the same id")
                    x = send()
                return self._apply(cid, x)
            except ExchangeTimeout:
                self._state(cid, "UNKNOWN", "no answer")
            except ExchangeReject as e:
                self._state(cid, "REJECTED", str(e))
                return None
        self.block(f"Order {cid} has an unknown state")
        return None

    def send(self, trade_id, role, symbol, side, type, qty, price=None, reduce_only=False, seq=0):
        cid = client_id(self.book, trade_id, role, seq)
        if self.db.rows("SELECT 1 FROM orders WHERE cid=?", cid):
            x = self.ex.get_order(cid)
            return x
        self.db.x("INSERT INTO orders VALUES(?,?,?,?,?,?,?,?,?,?,'NEW',0,0,?,?)", cid, trade_id, self.book, symbol, role, side, type, qty, price,
                  int(reduce_only), self.now, self.now)
        go = lambda: self.ex.place(cid, symbol, side, type, qty, price, reduce_only)
        self._state(cid, "SUBMITTED")
        try:
            return self._apply(cid, go())
        except ExchangeTimeout:
            self._state(cid, "UNKNOWN", "no answer")
            return self._resolve(cid, go)
        except ExchangeReject as e:
            self._state(cid, "REJECTED", str(e))
            return None

    def cancel(self, cid):
        for _ in range(3):
            try:
                return self._apply(cid, self.ex.cancel(cid))
            except ExchangeTimeout:
                continue
        self.block(f"Cancel of {cid} was not confirmed")

    def block(self, why):
        self.blocked = why
        self.db.incident(self.now, "entries_blocked", "high", f"{self.book}: {why}")

    # --- trades
    def open_trades(self):
        return [{**r, **json.loads(r["body"])} for r in self.db.rows("SELECT * FROM trades WHERE book=? AND status='OPEN'", self.book)]

    def _save(self, t):
        keep = {k: v for k, v in t.items() if k not in ("body",)}
        self.db.x("UPDATE trades SET status=?, closed=?, body=? WHERE id=?", t["status"], t.get("closed"), json.dumps(keep), t["id"])

    def open_trade(self, plan: dict, approval) -> dict | None:
        """plan comes from the engine, approval from shield.check. Both are required."""
        if not approval.approved or approval.qty <= 0:
            raise PermissionError("no risk approval")
        if self.blocked:
            return None
        tid = client_id(self.book, plan["strategy"], plan["symbol"], plan["signal_ts"])[3:15]
        if self.db.rows("SELECT 1 FROM trades WHERE id=?", tid):
            return None                                       # this signal was already acted on
        s, sym, flt = plan["side"], plan["symbol"], self.ex.filters[plan["symbol"]]
        t = {"id": tid, "book": self.book, "symbol": sym, "strategy": plan["strategy"], "side": s, "status": "OPENING", "opened": self.now, "closed": None,
             "qty": approval.qty, "planned_entry": plan["entry"], "atr": plan["atr"], "exit": plan["exit"], "expires": plan["expires"], "decision_id": plan.get("decision_id"),
             "liquidation": approval.liquidation, "max_risk_usd": approval.risk_usd, "regime": plan.get("regime"), "ev": plan.get("ev")}
        self.db.x("INSERT INTO trades VALUES(?,?,?,?,?,?,?,?,?)", tid, self.book, sym, plan["strategy"], s, "OPENING", self.now, None, json.dumps(t))
        e = self.send(tid, "entry", sym, s, "MARKET", approval.qty)
        if not e or e["filled"] <= 0:
            t["status"] = "CANCELED" if not self.blocked else "UNKNOWN"
            self._save(t)
            return None
        qty, px = e["filled"], e["avg"]
        # Stop and targets hang on the price the risk engine approved, not on the fill,
        # so slippage is a cost and never quietly moves the stop further away.
        risk = abs(plan["entry"] - plan["stop"])
        rnd = lambda p: round(round(p / flt.tick) * flt.tick, 8)
        t.update(status="OPEN", qty=qty, initial_qty=qty, entry=px, anchor=plan["entry"], risk=risk, stop=rnd(plan["stop"]), hit=0, best=plan["entry"], stop_seq=0, log=[])
        t["initial_stop"] = t["stop"]
        self._save(t)
        if not self._place_stop(t):
            self._emergency_close(t, "protective stop could not be confirmed")
            return None
        self._place_targets(t, rnd, flt)
        self._save(t)
        self.db.audit(self.book, "trade_opened", {"id": tid, "symbol": sym, "side": s, "qty": qty, "entry": px, "stop": t["stop"]})
        return t

    def _place_targets(self, t, rnd, flt):
        ex = Exit(**t["exit"])
        total = round(t["qty"] / flt.step)
        a, b = round(total * ex.fracs[0]), round(total * (ex.fracs[0] + ex.fracs[1]))      # rounding errors do not pile up on one target
        n = [a, b - a, total - b]
        lv = list(zip(ex.tps_r, n)) if min(n) > 0 else [(ex.tps_r[1], total)]     # only after a partial fill: one exit at TP2
        t["tps"] = []
        for i, (r, k) in enumerate(lv):
            q, p = round(k * flt.step, 8), rnd(t["anchor"] + t["side"] * r * t["risk"])
            x = self.send(t["id"], f"tp{i + 1}", t["symbol"], -t["side"], "TAKE_PROFIT", q, p, True)
            t["tps"].append({"price": p, "qty": q, "cid": x["cid"] if x else None, "filled": False})

    def _place_stop(self, t) -> bool:
        x = self.send(t["id"], "stop", t["symbol"], -t["side"], "STOP_MARKET", t["qty"], t["stop"], True, seq=t["stop_seq"])
        if not x:
            return False
        try:
            v = self.ex.get_order(x["cid"])                 # verify it really rests on the exchange
        except ExchangeTimeout:
            try:
                v = self.ex.get_order(x["cid"])
            except ExchangeTimeout:
                v = None
        ok = bool(v and v["status"] in ("NEW", "FILLED"))
        if ok:
            t["stop_cid"] = x["cid"]
        return ok

    def _emergency_close(self, t, why):
        self.block(f"{t['symbol']}: {why}")
        self.close(t, "emergency")

    def close(self, t, reason):
        p = self.ex.position(t["symbol"])
        if p:
            self.send(t["id"], f"close-{reason}", t["symbol"], -t["side"], "MARKET", abs(p["qty"]), None, True, seq=self.now)
        for x in self.ex.open_orders(t["symbol"]):
            self.cancel(x["cid"])
        t["forced_reason"] = reason
        self.sync(t)

    def sync(self, t):
        """Pull fills from the exchange into the trade. Returns True when the trade is closed."""
        ords = self.db.rows("SELECT * FROM orders WHERE trade_id=? AND book=? AND reduce_only=1", t["id"], self.book)
        exits = []
        for r in ords:
            x = self.ex.get_order(r["cid"])
            if x:
                self._apply(r["cid"], x) if MAP.get(x["status"], "CANCELED") != r["state"] and NEXT[r["state"]] else None
                if x["filled"]:
                    exits.append((r["role"], x["filled"], x["avg"], x["fee"]))
        for i, tp in enumerate(t.get("tps", [])):
            if not tp["filled"] and any(e[0] == f"tp{i + 1}" for e in exits):
                tp["filled"] = True
                t["hit"] += 1
                t["log"].append({"ts": self.now, "note": f"Target {i + 1} filled at {tp['price']}"})
        done = sum(e[1] for e in exits)
        t["qty"] = round(t["initial_qty"] - done, 8)
        if t["qty"] <= 1e-9:
            ent = self.db.rows("SELECT cid FROM orders WHERE trade_id=? AND book=? AND role='entry'", t["id"], self.book)[0]["cid"]
            fees = self.ex.get_order(ent)["fee"] + sum(e[3] for e in exits)
            gross = sum(t["side"] * (e[2] - t["entry"]) * e[1] for e in exits)
            t.update(status="CLOSED", closed=self.now, gross=gross, fees=fees, funding=t.get("funding", 0.0),
                     exit_price=sum(e[1] * e[2] for e in exits) / done)
            t["net"] = gross - fees - t["funding"]
            t["net_r"] = t["net"] / (t["risk"] * t["initial_qty"])
            last = exits and [e[0] for e in exits if e[0] == "stop"]
            t["reason"] = t.get("forced_reason") or (("trail_stop" if t["hit"] else "stop") if last else "targets")
            self.db.audit(self.book, "trade_closed", {"id": t["id"], "net": t["net"], "reason": t["reason"]})
        self._save(t)
        return t["status"] == "CLOSED"

    def manage(self, t, bar_high, bar_low):
        """Bar-close management: time exit and a stop that only tightens."""
        if self.now >= t["expires"]:
            self.close(t, "time")
            return
        s = t["side"]
        fav = bar_high if s > 0 else bar_low
        t["best"] = max(t["best"], fav) if s > 0 else min(t["best"], fav)
        p = Position(s, t["anchor"], t["risk"], t["atr"], Exit(**t["exit"]), stop=t["stop"], hit=t["hit"], best=t["best"])
        flt = self.ex.filters[t["symbol"]]
        new = round(round(p.desired_stop() / flt.tick) * flt.tick, 8)
        live = self.ex.get_order(t["stop_cid"])
        if (new - t["stop"]) * s > 0 or (live and abs(live["qty"] - t["qty"]) > 1e-9):
            old_cid, old_stop, old_seq = t["stop_cid"], t["stop"], t["stop_seq"]
            t["stop"], t["stop_seq"] = (new if (new - t["stop"]) * s > 0 else t["stop"]), old_seq + 1
            if self._place_stop(t):                          # new stop first, then remove the old one
                self.cancel(old_cid)
                if t["stop"] != old_stop:
                    t["log"].append({"ts": self.now, "note": f"Stop moved from {old_stop} to {t['stop']}"})
            else:
                q = self.ex.quotes[t["symbol"]]
                mark = q["bid"] if s > 0 else q["ask"]
                if (mark - t["stop"]) * s <= 0:              # price is already through the new level
                    self.close(t, "trail_stop")
                    return
                t["stop"] = old_stop                         # the old stop still protects the position
                t["log"].append({"ts": self.now, "note": "Stop update failed; previous stop kept"})
        self._save(t)

    def reconcile(self) -> list[str]:
        """Compare local trades with the exchange. Entries stay blocked until they agree."""
        issues = []
        for r in self.db.rows("SELECT * FROM orders WHERE book=? AND state IN ('NEW','SUBMITTED','UNKNOWN')", self.book):
            x = self.ex.get_order(r["cid"])
            if r["state"] == "NEW":
                self._state(r["cid"], "SUBMITTED", "reconcile")
            if x:
                self._apply(r["cid"], x)
            else:
                self._state(r["cid"], "REJECTED", "never reached the exchange")
            issues.append(f"order {r['role']} {r['symbol']} resolved to {x['status'] if x else 'not sent'}")
        for r in self.db.rows("SELECT * FROM trades WHERE book=? AND status IN ('OPENING','UNKNOWN')", self.book):
            t = json.loads(r["body"])
            e = self.db.rows("SELECT * FROM orders WHERE trade_id=? AND book=? AND role='entry'", r["id"], self.book)
            t["status"] = "CANCELED"
            self._save(t)
            if e and e[0]["filled"]:
                issues.append(f"{t['symbol']} entry filled during the outage")
        trades = {}
        for t in self.open_trades():
            if not self.sync(t):
                trades[t["symbol"]] = t
        pos = {p["symbol"]: p for p in self.ex.positions()}
        for sym, p in pos.items():
            t = trades.get(sym)
            if not t:
                issues.append(f"{sym} position {p['qty']} has no trade record; closing it")
                self.send(f"orphan-{sym}", "close-orphan", sym, -1 if p["qty"] > 0 else 1, "MARKET", abs(p["qty"]), None, True, seq=self.now)
                for x in self.ex.open_orders(sym):
                    self.ex.cancel(x["cid"])
            else:
                if abs(abs(p["qty"]) - t["qty"]) > 1e-9:
                    issues.append(f"{sym} size differs: exchange {abs(p['qty'])}, local {t['qty']}")
                    t["qty"] = abs(p["qty"])
                if not any(x["type"] == "STOP_MARKET" for x in self.ex.open_orders(sym)):
                    issues.append(f"{sym} had no protective stop")
                    t["stop_seq"] += 1
                    if not self._place_stop(t):
                        self.close(t, "emergency")
                        continue
                if not t.get("tps"):
                    f = self.ex.filters[sym]
                    self._place_targets(t, lambda v: round(round(v / f.tick) * f.tick, 8), f)
                self._save(t)
        for sym, t in trades.items():
            if sym not in pos and t["status"] == "OPEN":
                issues.append(f"{sym} trade is open locally but flat on the exchange")
                t.update(status="CLOSED", closed=self.now, reason="reconciled_flat", net=0.0, net_r=0.0, gross=0.0, fees=0.0)
                self._save(t)
        for i in issues:
            self.db.incident(self.now, "reconciliation", "medium", f"{self.book}: {i}")
        self.blocked = ""
        return issues
