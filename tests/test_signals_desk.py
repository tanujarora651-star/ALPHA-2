"""The live desk: parity with the backtest, duplicates, data faults, restarts, evidence rules, API and calculator."""
import json, re, time, types
import httpx, numpy as np, pandas as pd, pytest
from fastapi.testclient import TestClient
from alpha2 import feeds
from alpha2.config import SYMBOLS
from alpha2.signals import desk as D, model as M, research as R, stress
from alpha2.signals.feed import MinuteFeed
from alpha2.simulate import Bars
from conftest import ROOT
from test_signals_model import m1

MIN = pd.Timedelta("1min")
END = 27500


@pytest.fixture(scope="module")
def ev():
    return json.loads((ROOT / "research/signals.json").read_text())


@pytest.fixture(scope="module")
def data():
    d = m1(END + 1300, 8)                                     # the last 600 minutes only let the backtest finish
    lean = pd.Series(np.random.default_rng(2).normal(0, 1, len(d))).rolling(5).mean().to_numpy()
    d["taker_buy_volume"] = d.volume * np.clip(.5 + .35 * lean, .02, .98)
    return d


def make(tmp, ev, data, at=END, source="live"):
    d = D.Desk(tmp, ev, None, source)
    for s in SYMBOLS[:1]:
        d.start(s, data.iloc[:at])
    return d


def feed_bars(d, data, a, b, s=SYMBOLS[0], late=2000):
    for ts, r in data.iloc[a:b].iterrows():
        d.on_bar(s, ts, r.to_dict(), wall=D.ms(ts + MIN) + late)


@pytest.fixture(scope="module")
def played(tmp_path_factory, ev, data):
    d = make(tmp_path_factory.mktemp("d"), ev, data)
    feed_bars(d, data, END, END + 700)
    return d


def test_rules_match_the_published_evidence(ev):
    """The evidence file must come from exactly the rules in the code."""
    assert ev["rules"] == M.RULES
    assert ev["tested"][1] < "2026" and set(ev["families"]) == {f"{u[0]}|{u[1]}" for u in M.units()}
    for v in ev["families"].values():
        assert (v["status"] == "PASSED_HISTORY") <= all(v["gates"].values())


def test_live_equals_backtest(played, ev, data):
    """Fed minute by minute, the desk finds the same setups and the same results as the backtest."""
    n = 0
    F = {tf: M.build(data, tf) for tf in ("1m", "15m")}
    t0 = D.ms(data.index[END] + MIN)
    b = Bars(data, None)
    for _, cfg, _ in played.units:
        fam, mode, tf, p = M.parse(cfg)
        f = F[tf]
        sig = M.signals(f, fam, p)
        sig.loc[f.close_ts < pd.Timestamp(t0, unit="ms", tz="UTC"), "side"] = 0
        want, _ = R.simulate((b.o, b.h, b.l, b.c), b, f, sig, mode, tf)
        got = {r["ts"]: r for r in played.db.rows("SELECT * FROM signals WHERE cfg=? AND status='CLOSED'", cfg)}
        got = {json.loads(r["result"])["entry_ts"]: json.loads(r["result"]) for r in got.values()}
        for w in want[want.exit_ts <= data.index[END + 700]].itertuples():
            k = D.ms(w.entry_ts)
            assert k in got, (cfg, w.entry_ts)
            assert got[k]["net_r"] == pytest.approx(w.net_r, abs=1e-3) and got[k]["reason"] == w.reason
            n += 1
    assert n >= 5


def test_duplicate_and_replayed_bars_change_nothing(played, data):
    dump = lambda: played.db.rows("SELECT * FROM signals ORDER BY id")
    a = dump()
    assert len(a) > 20
    feed_bars(played, data, END + 600, END + 700)
    played.follow(SYMBOLS[0])
    played.find(SYMBOLS[0], data.index[END + 699] + MIN, list(M.MIN), D.ms(data.index[END + 699] + MIN))
    assert dump() == a


def test_restart_finishes_what_was_open(tmp_path, ev, data, played):
    """Stop in the middle, start again later: open setups get the outcome they would have had, and setups from the gap never count."""
    d = make(tmp_path, ev, data)
    feed_bars(d, data, END, END + 300)
    before = {r["id"] for r in d.db.rows("SELECT id FROM signals")}
    e = make(tmp_path, ev, data, END + 700)
    after = {r["id"]: r for r in e.db.rows("SELECT * FROM signals")}
    new = [r for i, r in after.items() if i not in before]
    assert before <= set(after) and new and all(r["source"] == "backfill" and not r["counts"] and r["ts"] > D.ms(data.index[END + 299]) for r in new)
    ref = {r["id"]: r for r in played.db.rows("SELECT * FROM signals")}
    same = [i for i in after if i in ref and ref[i]["status"] == "CLOSED"]
    assert same and all(after[i]["net_r"] == pytest.approx(ref[i]["net_r"]) for i in same)


def test_only_live_timely_healthy_rows_count(tmp_path, ev, data):
    late, rep, bad = (make(tmp_path / k, ev, data, source=src) for k, src in (("a", "live"), ("b", "replay"), ("c", "live")))
    feed_bars(late, data, END, END + 120, late=200_000)
    feed_bars(rep, data, END, END + 120)
    hole = data.drop(data.index[END + 3])
    feed_bars(bad, hole, END, END + 25)
    for d in (late, rep, bad):
        r = d.db.rows("SELECT counts, why FROM signals")
        assert r and not any(x["counts"] for x in r if d is not bad or x["why"].startswith("Data"))
    assert "minutes missing" in bad.issue[SYMBOLS[0]]
    assert any(r["why"].startswith("Data problem") for r in bad.db.rows("SELECT why FROM signals"))
    f = late.forward()
    assert all(x["n"] == 0 and not x["ready"] for x in f.values())


def test_backfill_is_true_labelled_and_never_counts(tmp_path, ev, data, played):
    """Worked out afterwards, a setup has the same plan and outcome as when it was seen live, but no weight."""
    d = make(tmp_path, ev, data, END + 700)
    rows = {r["id"]: r for r in d.db.rows("SELECT * FROM signals")}
    live = {r["id"]: r for r in played.db.rows("SELECT * FROM signals WHERE source='live' AND family NOT IN ('random_entry','simple_momentum')")}
    assert rows and all(r["source"] == "backfill" and r["counts"] == 0 for r in rows.values()) and all(f["n"] == 0 for f in d.forward().values())
    both = [i for i in live if i in rows and live[i]["status"] == rows[i]["status"]]
    assert len(both) > 0.8 * len(live)
    for i in both:
        assert json.loads(rows[i]["plan"])["stop"] == pytest.approx(json.loads(live[i]["plan"])["stop"], rel=1e-6)
        assert rows[i]["net_r"] == pytest.approx(live[i]["net_r"], abs=1e-3)
    make(tmp_path / "again", ev, data, END + 700).start(SYMBOLS[0], data.iloc[:END + 700])


def test_corrupt_bar_is_refused_and_a_hole_voids_open_setups(tmp_path, ev, data):
    d, s = make(tmp_path, ev, data), SYMBOLS[0]
    r = data.iloc[END].to_dict()
    for bad in ({**r, "high": r["low"] * .9}, {**r, "close": float("nan")}, {**r, "taker_buy_volume": r["volume"] * 2}):
        d.on_bar(s, data.index[END], bad)
        assert d.m1[s].index[-1] == data.index[END - 1] and d.issue[s]
    p = M.plan(100.0, 1, 98.0, 1.0, "SCALP", "5m")
    ts = D.ms(data.index[END])
    d.db.x("INSERT INTO signals VALUES('x','live','spot','r',?,'SCALP','breakout','5m','c',1,?,?,1,'WAITING','',?,'{}',NULL,NULL,NULL)", s, ts, ts, json.dumps(p))
    feed_bars(d, data.drop(data.index[END + 2]), END, END + 5)
    x = d.db.rows("SELECT * FROM signals WHERE id='x'")[0]
    assert x["status"] == "VOID" and x["counts"] == 0


def live_feed(price=100.0, age=0.0, spread=0.0001, ref=None):
    f = MinuteFeed()
    f.v = "spot"
    now = time.time()
    f.book = {s: {"bid": price, "ask": price * (1 + spread), "bid_usd": 5.0, "ask_usd": 5.0, "wall": now - age} for s in SYMBOLS}
    if ref:
        f.ref = {s: (ref, now) for s in SYMBOLS}
    return f


def test_no_trade_says_why(tmp_path, ev, data):
    d, s = make(tmp_path, ev, data), SYMBOLS[0]
    assert "Loading" in d.verdict(s, "SCALP", d.proofs())["reasons"][0]
    d.stage = "live"
    now = pd.Timestamp.now("UTC").floor("min")
    fresh = data.iloc[:END].copy()
    fresh.index = pd.date_range(end=now - MIN, periods=END, freq="1min", name="ts")
    d.start(s, fresh)
    for f, words in ((live_feed(age=40), "not updated"), (live_feed(ref=90.0), "Coinbase"), (live_feed(spread=0.002), "gap between buy and sell"), (MinuteFeed(), "No order book")):
        f.v, d.feed = "spot", f
        v = d.verdict(s, "SCALP", d.proofs())
        assert v["verdict"] == "NO TRADE" and any(words in r for r in v["reasons"]), v
    d.feed = live_feed()
    v = d.verdict(s, "INTRADAY", d.proofs())
    assert v["verdict"] == "NO TRADE" and v["reasons"] and not d.problems(s) and "proved" in v["reasons"][0]
    d.m1[s] = d.m1[s].iloc[:-5]
    assert any("seconds old" in r for r in d.problems(s))
    d.m1[s] = fresh
    d.peer = D.agreement(types.SimpleNamespace(bars={s: pd.DataFrame({"close": [1.0]}, index=[fresh.index[-1] - 4 * MIN])}, feed=d.feed), d)
    assert any("disagree" in r for r in d.problems(s))


def test_validation_needs_history_and_forward(tmp_path, ev, data):
    """No route from a good backtest, or from a lucky week, to a validated label."""
    e = json.loads(json.dumps(ev))
    u = "vwap_reclaim|INTRADAY"
    d = make(tmp_path, e, data)
    good = {"ready": True}
    assert d.proof(u, "FAILED", good) == "FAILED" and d.proof(u, "PASSED_HISTORY", {"ready": False}) == "EXPERIMENTAL" and d.proof(u, "PASSED_HISTORY", good) == "VALIDATED"
    e["rules"] = "other"
    assert d.proof(u, "PASSED_HISTORY", good) == "EXPERIMENTAL"
    day = 86_400_000
    r = np.random.default_rng(1)
    assert not D.forward_stats([(i, 2.0) for i in range(500)])["ready"]                              # one day
    assert not D.forward_stats([(i * day, 1.0) for i in range(99)])["ready"]                          # too few
    assert not D.forward_stats([(i * day // 4, x) for i, x in enumerate(r.normal(0, 1, 400))])["ready"]        # noise
    assert D.forward_stats([(i * day // 4, x) for i, x in enumerate(r.normal(.4, 1, 400))])["ready"]


def test_explanations_and_plan_are_complete(played):
    rows = played.db.rows("SELECT * FROM signals")
    assert {"SKIPPED"} < {r["status"] for r in rows}
    for r in rows:
        c, p = json.loads(r["context"]), json.loads(r["plan"])
        assert c["for"] and c["against"] and len(p["tps"]) == len(p["net_rr"]) == 3
        assert (r["status"] == "SKIPPED") == bool(r["why"]) or r["status"] == "MISSED"
        assert p["eligible"] or r["status"] == "SKIPPED"


# --- feed
def kl(t, p=100.0):
    return [t, str(p), str(p + 1), str(p - 1), str(p), "10", t + 59_999, "1000", 5, "4", "400", "0"]


def test_minute_feed_messages_and_paging(tmp_path):
    f = MinuteFeed()

    def h(r):
        if "fapi" in r.url.host:
            return httpx.Response(451)
        if r.url.path.endswith("time"):
            return httpx.Response(200, json={"serverTime": int(time.time() * 1000)})
        assert r.url.params["interval"] == "1m"
        t, now, out = -(-int(r.url.params["startTime"]) // 60_000) * 60_000, int(time.time() * 1000), []
        while t <= now and len(out) < 1000:
            out.append(kl(t)); t += 60_000
        return httpx.Response(200, json=out)
    f.http = httpx.Client(transport=httpx.MockTransport(h))
    b = f.load("BTCUSDT", 2500)
    assert f.v == "spot" and len(b) in (2499, 2500) and (b.index.to_series().diff().dropna() == MIN).all() and b.index[-1] + MIN <= pd.Timestamp.now("UTC") + pd.Timedelta("1s")
    for t, m, q in ((1, True, "2"), (2, False, "3"), (70_000, False, "1")):
        f.take("btcusdt@aggTrade", {"T": t, "p": "100", "q": q, "m": m})
    assert list(f.tape["BTCUSDT"]) == [(70_000, 100.0)]                                                # older than a minute is dropped
    f.take("btcusdt@depth20@1000ms", {"bids": [["101", "1"]], "asks": [["100", "2"]]})
    assert "BTCUSDT" not in f.book                                                                     # crossed book
    f.take("btcusdt@depth20@1000ms", {"bids": [["99", "1"]], "asks": [["100", "2"]]})
    assert f.book["BTCUSDT"]["ask"] == 100
    k = lambda ts, x: {"k": {"t": D.ms(ts), "x": x, "o": "1", "h": "2", "l": "1", "c": "2", "v": "3", "q": "4", "V": "1"}}
    nx = f.last_bar["BTCUSDT"] + MIN
    assert f.take("btcusdt@kline_1m", k(nx, False)) is None and f.forming["BTCUSDT"][0] == nx
    assert f.take("btcusdt@kline_1m", k(nx, True))[1] == nx and f.take("btcusdt@kline_1m", k(nx + MIN, True)) is None      # a skipped minute goes to repair


# --- API
@pytest.fixture
def client(tmp_path, registry, oracle_model, played):
    from alpha2.api import make_app
    from alpha2.engine import Engine
    e = Engine(tmp_path, registry, oracle_model, feeds.BinanceFeed(tmp_path))
    played.stage = "live"
    for s in SYMBOLS:
        played.m1[s] = played.m1[SYMBOLS[0]]
        played.issue[s] = ""
        for tf in M.MIN:
            if tf not in ("1h", "4h"):
                played.F[s, tf] = played.F[SYMBOLS[0], tf]
    played.feed = played.feed or live_feed()
    app = make_app(e, None, "pw", played)
    return TestClient(app), TestClient(make_app(e, None, "pw", None, "no minutes")), played


def test_api(client):
    c, off, d = client
    paths = ["/api/signals", "/api/signals/candles", "/api/signals/journal", "/api/signals/decisions", "/api/signals/evidence", "/api/signals/replay?id=x", "/api/signals/stress"]
    assert all(c.get(p).status_code == 401 for p in paths)
    for x in (c, off):
        assert x.post("/api/login", json={"password": "pw"}, headers={"x-alpha2": "1"}).status_code == 200
    s = c.get("/api/signals").json()
    assert s["available"] and len(s["markets"]) == 4 and all(v["verdict"] == "NO TRADE" and v["reasons"] for m in s["markets"] for v in m["verdicts"].values())
    j = c.get("/api/signals/journal?status=CLOSED").json()
    assert j and all(x["status"] == "CLOSED" and x["family"] not in M.BASELINES for x in j)
    r = c.get("/api/signals/replay", params={"id": j[0]["id"]}).json()
    assert r["bars"][0][0] * 1000 < j[0]["ts"] < r["bars"][-1][0] * 1000
    for tf in M.MIN:
        k = c.get(f"/api/signals/candles?tf={tf}").json()
        assert k["candles"]
    assert c.get("/api/signals/candles?tf=2m").status_code == 400 and c.get("/api/signals/candles?symbol=DOGE").status_code == 404 and c.get("/api/signals/replay?id=no").status_code == 404
    e = c.get("/api/signals/evidence").json()
    assert e["trials"] == 137 and all("forward" in v for v in e["families"].values())
    assert c.get("/api/signals/stress?leverage=500").status_code == 400 and c.get("/api/signals/stress?leverage=50").json()["allowed"] is False
    assert off.get("/api/signals").json() == {"available": False, "why": "no minutes"} and off.get("/api/signals/journal").status_code == 503
    assert not any("POST" in getattr(r, "methods", ()) for r in c.app.routes if "signals" in getattr(r, "path", ""))


def test_desk_cannot_reach_orders():
    for f in (ROOT / "backend/alpha2/signals").glob("*.py"):
        assert not re.search(r"^\s*(from|import).*\b(oms|exchange|shield|engine)\b", f.read_text(), re.M), f.name


# --- calculator
def flat(n=5000, w=0.0):
    p = np.full(n, 100.0)
    return p, p * (1 + w), p * (1 - w), p


def test_leverage_arithmetic():
    x = stress.calculate(flat(), 1000, 50, 0.5, 2, 1)
    assert x["liquidation_pct"] == pytest.approx(1.5) and x["cost_usd"] == pytest.approx(70) and x["cost_pct_of_margin"] == pytest.approx(7)
    assert x["loss_at_stop_usd"] == pytest.approx(1000 * 50 * .0064) and x["gain_at_target_usd"] == pytest.approx(1000 * 50 * .0086)
    assert x["move_needed_pct"] == pytest.approx(2.14) and x["win_rate_needed"] == pytest.approx(.0064 / .015)
    assert x["median_end"] == pytest.approx(930) and x["chance_double"] == 0 and not x["allowed"]          # nothing moves: only the costs remain
    y = stress.calculate(flat(w=.02), 1000, 50, 2, 2, 3)
    assert not y["stop_works"] and y["chance_liquidated"] == 1 and y["median_end"] == 0 and y["loss_at_stop_usd"] == 1000
    assert stress.calculate(flat(), 1000, 3, 0.5, 2, 1)["allowed"]
    with pytest.raises(ValueError):
        stress.calculate(flat(), 1000, 1 / .004, 0.5, 2, 1)


def test_more_leverage_is_never_safer(data):
    b = [data[k].to_numpy() for k in ("open", "high", "low", "close")]
    lose = [stress.calculate(b, 1000, lev, 1.0, 2, 5)["chance_lose_half"] for lev in (3, 10, 25, 50, 100)]
    assert lose == sorted(lose) and lose[0] < lose[-1]


def test_a_fault_is_shown_and_the_desk_starts_again(tmp_path, ev, data, monkeypatch):
    import asyncio
    closed, starts, real = [], [], asyncio.sleep

    class Feed:
        v, name = "spot", "test"

        def load(self, s, n):
            starts.append(s)
            return data.iloc[:END]

        async def events(self):
            try:
                yield ("bar", SYMBOLS[0], data.index[END], {"open": "broken"})
                await real(3600)
            finally:
                closed.append(1)
    d = D.Desk(tmp_path, ev, Feed())
    monkeypatch.setattr(D.Desk, "start", lambda self, s, m: self.m1.__setitem__(s, m))
    seen = []

    async def nap(t):
        seen.append((d.stage, d.error, d.problems(SYMBOLS[0]), list(closed)))
        if len(seen) == 2:
            raise asyncio.CancelledError
        await real(0)
    monkeypatch.setattr(D.asyncio, "sleep", nap)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(d.run())
    assert [x[0] for x in seen] == ["retrying"] * 2 and "KeyError" in seen[0][1] and "No market data" in seen[0][2][0]
    assert len(starts) == 8 and [len(x[3]) for x in seen] == [1, 2]


def test_spot_and_futures_evidence_stay_apart(tmp_path, ev):
    d = D.Desk(tmp_path, ev, live_feed())
    cfg = d.units[0][1]
    for i, v in enumerate(("spot", "futures", "futures")):
        d.db.x("INSERT INTO signals(id,venue,rules,cfg,counts,status,ts,net_r) VALUES(?,?,?,?,1,'CLOSED',?,1)", str(i), v, M.RULES, cfg, i)
    assert d.forward()[d.units[0][0]]["n"] == 1
    d.feed.v = "futures"
    assert d.forward()[d.units[0][0]]["n"] == 2
