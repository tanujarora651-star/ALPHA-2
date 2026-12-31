"""Paper exchange: a separate component with its own database, so the bot has to
submit, query and reconcile exactly as it would against a real venue."""
from __future__ import annotations
import json, sqlite3, threading
from .config import Costs


class ExchangeTimeout(Exception):
    """No answer. The order may or may not have been accepted."""


class ExchangeReject(Exception):
    pass


class PaperExchange:
    def __init__(self, path: str, cash: float, filters: dict, costs: Costs = Costs(), max_leverage: float = 5):
        self.lock = threading.RLock()
        self.c = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA journal_mode=WAL")
        self.c.executescript("""CREATE TABLE IF NOT EXISTS o(cid TEXT PRIMARY KEY, symbol TEXT, side INT, type TEXT, qty REAL, price REAL, reduce_only INT, status TEXT, filled REAL, avg REAL, fee REAL, ts INT);
          CREATE TABLE IF NOT EXISTS p(symbol TEXT PRIMARY KEY, qty REAL, avg REAL);
          CREATE TABLE IF NOT EXISTS a(k TEXT PRIMARY KEY, v REAL);""")
        self.c.execute("INSERT OR IGNORE INTO a VALUES('cash',?)", (cash,))
        self.c.execute("INSERT OR IGNORE INTO a VALUES('initial',?)", (cash,))
        self.filters, self.costs, self.max_leverage = filters, costs, max_leverage
        self.quotes: dict[str, dict] = {}
        self.now = 0
        self.faults: list[str] = []         # test hook: consumed one per matching call

    def _fault(self, name):
        if name in self.faults:
            self.faults.remove(name)
            return True
        return False

    # --- market data in
    def on_quote(self, symbol, bid, ask, ts, bids=None, asks=None):
        self.quotes[symbol] = {"bid": bid, "ask": ask, "bids": bids, "asks": asks}
        self.now = ts

    def on_range(self, symbol, o, h, l, ts):
        """Price path since the last call. If a stop and a target are both inside, the stop fills."""
        with self.lock:
            self.now = max(self.now, ts)
            pos = self.position(symbol)
            if not pos:
                return
            s = 1 if pos["qty"] > 0 else -1
            adverse, favour = (l, h) if s > 0 else (h, l)
            orders = [x for x in self.open_orders(symbol) if x["reduce_only"]]
            for x in [x for x in orders if x["type"] == "STOP_MARKET"]:
                if (adverse - x["price"]) * s <= 0:
                    px = o if (o - x["price"]) * s < 0 else x["price"]
                    self._fill(x["cid"], px * (1 - s * self.costs.slippage))
                    break
            for x in sorted((x for x in orders if x["type"] == "TAKE_PROFIT"), key=lambda x: s * x["price"]):
                if self.position(symbol) and (favour - x["price"]) * s >= 0:
                    self._fill(x["cid"], x["price"] * (1 - s * self.costs.slippage))
            if not self.position(symbol):
                for x in self.open_orders(symbol):
                    self.c.execute("UPDATE o SET status='CANCELED' WHERE cid=?", (x["cid"],))

    def on_funding(self, symbol, rate, price):
        with self.lock:
            p = self.position(symbol)
            if p:
                self._cash(-p["qty"] * price * rate)

    # --- account
    def _cash(self, d):
        self.c.execute("UPDATE a SET v=v+? WHERE k='cash'", (d,))

    def cash(self):
        return self.c.execute("SELECT v FROM a WHERE k='cash'").fetchone()["v"]

    def equity(self):
        with self.lock:
            e = self.cash()
            for p in self.positions():
                q = self.quotes.get(p["symbol"])
                mark = (q["bid"] if p["qty"] > 0 else q["ask"]) if q else p["avg"]
                e += p["qty"] * (mark - p["avg"])
            return e

    def positions(self):
        return [dict(r) for r in self.c.execute("SELECT * FROM p WHERE qty<>0")]

    def position(self, symbol):
        r = self.c.execute("SELECT * FROM p WHERE symbol=? AND qty<>0", (symbol,)).fetchone()
        return dict(r) if r else None

    def open_orders(self, symbol=None):
        q = "SELECT * FROM o WHERE status IN ('NEW','PARTIALLY_FILLED')"
        return [dict(r) for r in (self.c.execute(q + " AND symbol=?", (symbol,)) if symbol else self.c.execute(q))]

    def get_order(self, cid):
        if self._fault("timeout_query"):
            raise ExchangeTimeout(cid)
        r = self.c.execute("SELECT * FROM o WHERE cid=?", (cid,)).fetchone()
        return dict(r) if r else None

    # --- orders
    def place(self, cid, symbol, side, type, qty, price=None, reduce_only=False):
        with self.lock:
            if self._fault("timeout_before_accept"):
                raise ExchangeTimeout(cid)
            old = self.c.execute("SELECT * FROM o WHERE cid=?", (cid,)).fetchone()
            if old:                                    # duplicate request: same order, never a second one
                return dict(old)
            if type == "STOP_MARKET" and self._fault("reject_stop"):
                raise ExchangeReject("stop order rejected")
            f, q = self.filters[symbol], self.quotes.get(symbol)
            if not q:
                raise ExchangeReject("no market")
            if qty <= 0 or abs(qty / f.step - round(qty / f.step)) > 1e-6:
                raise ExchangeReject("quantity precision")
            if price is not None and abs(price / f.tick - round(price / f.tick)) > 1e-4:
                raise ExchangeReject("price precision")
            ref = price or (q["ask"] if side > 0 else q["bid"])
            if not reduce_only and qty * ref < f.min_notional:
                raise ExchangeReject("minimum notional")
            if not reduce_only and qty * ref + sum(abs(p["qty"]) * p["avg"] for p in self.positions()) > self.max_leverage * self.equity():
                raise ExchangeReject("insufficient margin")
            if reduce_only and not self.position(symbol):
                raise ExchangeReject("reduce-only without a position")
            if type == "STOP_MARKET":
                mark = q["bid"] if side < 0 else q["ask"]
                if (mark - price) * -side <= 0:
                    raise ExchangeReject("stop would trigger immediately")
            self.c.execute("INSERT INTO o VALUES(?,?,?,?,?,?,?,'NEW',0,0,0,?)", (cid, symbol, side, type, qty, price, int(reduce_only), self.now))
            if type == "MARKET":
                part = self._fault("partial_fill")
                px, got = self._walk(q, side, qty * (0.5 if part else 1.0))
                got = round(int(got / f.step + 1e-9) * f.step, 8)
                self._fill(cid, px, got)
                if got < qty:
                    self.c.execute("UPDATE o SET status=? WHERE cid=?", ("EXPIRED", cid))
            if self._fault("timeout_after_accept"):
                raise ExchangeTimeout(cid)
            return self.get_order(cid)

    def _walk(self, q, side, qty):
        """Average price from the visible book, or the touch plus assumed slippage without one."""
        book = q["asks"] if side > 0 else q["bids"]
        if not book:
            return (q["ask"] if side > 0 else q["bid"]) * (1 + side * self.costs.slippage), qty
        left, cost = qty, 0.0
        for px, size in book:
            t = min(left, size)
            cost += t * px
            left -= t
            if left <= 1e-12:
                break
        done = qty - left
        return (cost / done if done else 0.0), done

    def _fill(self, cid, px, qty=None):
        x = dict(self.c.execute("SELECT * FROM o WHERE cid=?", (cid,)).fetchone())
        qty = x["qty"] if qty is None else qty
        p = self.position(x["symbol"]) or {"qty": 0.0, "avg": 0.0}
        if x["reduce_only"]:
            qty = min(qty, abs(p["qty"]))
        if qty <= 0:
            self.c.execute("UPDATE o SET status='EXPIRED' WHERE cid=?", (cid,))
            return
        fee, signed, old = qty * px * self.costs.taker, x["side"] * qty, p["qty"]
        new = round(old + signed, 8)
        self.c.execute("BEGIN")
        if old * signed >= 0:
            avg = (abs(old) * p["avg"] + qty * px) / (abs(old) + qty)
        else:
            closed = min(abs(old), qty)
            self._cash(closed * (px - p["avg"]) * (1 if old > 0 else -1))
            avg = p["avg"] if old * new > 0 else px
        self._cash(-fee)
        self.c.execute("INSERT INTO p VALUES(?,?,?) ON CONFLICT(symbol) DO UPDATE SET qty=excluded.qty, avg=excluded.avg", (x["symbol"], new, avg))
        self.c.execute("UPDATE o SET status='FILLED', filled=?, avg=?, fee=? WHERE cid=?", (qty, px, fee, cid))
        self.c.execute("COMMIT")

    def cancel(self, cid):
        if self._fault("timeout_cancel"):
            raise ExchangeTimeout(cid)
        self.c.execute("UPDATE o SET status='CANCELED' WHERE cid=? AND status IN ('NEW','PARTIALLY_FILLED')", (cid,))
        return self.get_order(cid)
