"""SQLite journal (WAL). One writer process, enforced by a lease row."""
from __future__ import annotations
import hashlib, json, os, sqlite3, threading, time, uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS decisions(id INTEGER PRIMARY KEY, ts INTEGER, book TEXT, symbol TEXT, strategy TEXT, side INTEGER, verdict TEXT, reason TEXT, body TEXT);
CREATE TABLE IF NOT EXISTS orders(cid TEXT PRIMARY KEY, trade_id TEXT, book TEXT, symbol TEXT, role TEXT, side INTEGER, type TEXT, qty REAL, price REAL, reduce_only INTEGER, state TEXT, filled REAL DEFAULT 0, avg REAL DEFAULT 0, ts INTEGER, updated INTEGER);
CREATE TABLE IF NOT EXISTS order_events(id INTEGER PRIMARY KEY, cid TEXT, ts INTEGER, old TEXT, new TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS trades(id TEXT PRIMARY KEY, book TEXT, symbol TEXT, strategy TEXT, side INTEGER, status TEXT, opened INTEGER, closed INTEGER, body TEXT);
CREATE TABLE IF NOT EXISTS equity(ts INTEGER, book TEXT, equity REAL, PRIMARY KEY(ts, book));
CREATE TABLE IF NOT EXISTS incidents(id INTEGER PRIMARY KEY, ts INTEGER, kind TEXT, severity TEXT, detail TEXT, resolved INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS forecasts(ts INTEGER, symbol TEXT, horizon INTEGER, price REAL, body TEXT, outcome REAL, PRIMARY KEY(ts, symbol, horizon));
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, ts INTEGER, actor TEXT, action TEXT, detail TEXT, prev TEXT, hash TEXT);
CREATE TABLE IF NOT EXISTS lease(id INTEGER PRIMARY KEY CHECK(id=1), owner TEXT, until REAL);
CREATE INDEX IF NOT EXISTS i_dec ON decisions(ts); CREATE INDEX IF NOT EXISTS i_tr ON trades(book, status);
"""


class LeaseHeld(RuntimeError):
    pass


class DB:
    def __init__(self, path: str):
        self.path = path
        self.lock = threading.RLock()
        self.c = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA journal_mode=WAL")
        self.c.execute("PRAGMA synchronous=FULL")
        self.c.executescript(SCHEMA)
        self.owner = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"

    def x(self, q, *a):
        with self.lock:
            return self.c.execute(q, a)

    def rows(self, q, *a):
        with self.lock:
            return [dict(r) for r in self.c.execute(q, a).fetchall()]

    def get(self, k, default=None):
        r = self.rows("SELECT v FROM kv WHERE k=?", k)
        return json.loads(r[0]["v"]) if r else default

    def put(self, k, v):
        self.x("INSERT INTO kv VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", k, json.dumps(v))

    def take_lease(self, ttl=30.0):
        """Only one process may run the executor. Raises LeaseHeld if another one is alive."""
        with self.lock:
            self.c.execute("BEGIN IMMEDIATE")
            try:
                r = self.c.execute("SELECT owner, until FROM lease WHERE id=1").fetchone()
                if r and r["owner"] != self.owner and r["until"] > time.time():
                    raise LeaseHeld(r["owner"])
                self.c.execute("INSERT INTO lease VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET owner=excluded.owner, until=excluded.until",
                               (self.owner, time.time() + ttl))
                self.c.execute("COMMIT")
            except BaseException:
                self.c.execute("ROLLBACK")
                raise

    def drop_lease(self):
        self.x("DELETE FROM lease WHERE owner=?", self.owner)

    @staticmethod
    def _h(prev, ts, actor, action, detail):
        return hashlib.sha256(f"{prev}|{ts}|{actor}|{action}|{detail}".encode()).hexdigest()

    def audit(self, actor, action, detail=""):
        """Append-only and hash-chained, so later edits are detectable."""
        d = detail if isinstance(detail, str) else json.dumps(detail, sort_keys=True, default=str)
        with self.lock:
            r = self.c.execute("SELECT hash FROM audit ORDER BY id DESC LIMIT 1").fetchone()
            prev, ts = (r["hash"] if r else ""), int(time.time() * 1000)
            self.c.execute("INSERT INTO audit(ts,actor,action,detail,prev,hash) VALUES(?,?,?,?,?,?)",
                           (ts, actor, action, d, prev, self._h(prev, ts, actor, action, d)))

    def verify_audit(self) -> bool:
        prev = ""
        for r in self.rows("SELECT * FROM audit ORDER BY id"):
            if r["prev"] != prev or r["hash"] != self._h(prev, r["ts"], r["actor"], r["action"], r["detail"]):
                return False
            prev = r["hash"]
        return True

    def incident(self, ts, kind, severity, detail):
        self.x("INSERT INTO incidents(ts,kind,severity,detail) VALUES(?,?,?,?)", ts, kind, severity, detail)
        self.audit("guardian", kind, detail)
