import asyncio, json
import numpy as np, pandas as pd, pytest
from fastapi.testclient import TestClient
from alpha2 import feeds
from alpha2.api import make_app
from alpha2.config import SYMBOLS
from alpha2.engine import Engine
from alpha2.oms import OMS
from conftest import synth


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    d = tmp_path_factory.mktemp("pq")
    for i, s in enumerate(SYMBOLS):
        b = synth(36500, seed=i + 20, px=[50000, 3000, 150, 600][i])
        b.to_parquet(d / f"{s}_5m.parquet")
        pd.DataFrame({"last_funding_rate": 1e-4}, index=b.index[::96]).to_parquet(d / f"{s}_funding.parquet")
        pd.DataFrame({k: 1.5 + np.sin(np.arange(len(b)) / 200 + i) / 4 for k in feeds.METRICS}, index=b.index).to_parquet(d / f"{s}_metrics.parquet")
    return d


START = pd.Timestamp("2026-01-01", tz="UTC") + 34900 * pd.Timedelta("5min")


def make(root, d, registry, oracle_model, hours=8, start=START, **k):
    f = feeds.ReplayFeed(root, start.tz_localize(None), (start + pd.Timedelta(hours=hours)).tz_localize(None))
    return Engine(d, registry, oracle_model, f, **k)


def force(e, sym="BTCUSDT", side=1):
    """Open a challenger position through the real path."""
    from alpha2.strategies import BY_NAME
    st = e.tradable[0]
    fr = e.F[sym, st["tf"]].iloc[-1]
    c = {"st": st, "fam": BY_NAME[st["name"]], "symbol": sym, "side": side, "signal_ts": e.now, "price": e.quote[sym]["ask"], "atr": float(fr.atr), "expiry": e.now + 10**6}
    c.update(entry=e.quote[sym]["ask"], risk=2 * c["atr"])
    c["ev"] = {"mean_r": 0.1, "lower_r": 0.01, "upper_r": 0.2, "cost_r": 0.05, "win_rate": 0.4, "win_lo": 0.35, "win_hi": 0.45, "sample": 100}
    e._ood = lambda r: []
    e.limits.max_atr_pct_percentile = 1.0
    e._decide(e.books[1], c)


def test_replay_runs_and_main_book_stays_flat(root, tmp_path, registry, oracle_model):
    e = make(root, tmp_path, registry, oracle_model)
    asyncio.run(e.run())
    assert e.counts["bars"] == 8 * 12 * 4 and e.counts["evaluations"] == 8
    assert not e.db.rows("SELECT 1 FROM trades WHERE book='main'")
    assert e.db.rows("SELECT count(*) n FROM forecasts WHERE outcome IS NOT NULL")[0]["n"] > 0
    json.dumps(e.snapshot())


def test_kill_flattens_and_survives_restart(root, tmp_path, registry, oracle_model):
    e = make(root, tmp_path, registry, oracle_model)
    e.warm()
    force(e)
    assert e.books[1].ex.positions(), e.db.rows("SELECT verdict, reason FROM decisions")
    e.control("kill")
    assert not e.books[1].ex.positions() and not e.books[1].ex.open_orders()
    with pytest.raises(ValueError):
        e.control("start")
    e.db.drop_lease()
    e2 = make(root, tmp_path, registry, oracle_model)
    e2.warm()
    assert e2.killed and not e2.running
    force(e2, "ETHUSDT")
    assert not e2.books[1].ex.positions()


def test_restart_keeps_position_and_applies_missed_stop(root, tmp_path, registry, oracle_model):
    e = make(root, tmp_path, registry, oracle_model)
    e.warm()
    force(e)
    t = e.books[1].oms.open_trades()[0]
    e.db.put("seen", e.now)
    e.db.drop_lease()
    e2 = make(root, tmp_path, registry, oracle_model, start=START + pd.Timedelta("20h"))
    lo = e2.feed.d["BTCUSDT"][0]
    ix = lo.index.get_loc(START) + 30
    lo.iloc[ix, lo.columns.get_loc("low")] = t["stop"] * 0.99
    e2.feed.resume = lambda ts: None                    # simulate 20 hours offline
    e2.warm()
    assert not e2.books[1].ex.positions() and not e2.books[1].oms.open_trades()


def test_second_process_stands_by_until_lease_lapses(root, tmp_path, registry, oracle_model):
    from alpha2.db import DB
    dead = DB(str(tmp_path / "alpha2.db"))
    dead.take_lease(ttl=0.6)                            # a crashed process never releases its lease
    e = make(root, tmp_path, registry, oracle_model, hours=1)
    e.retry_s = 0.1

    async def go():
        t = asyncio.create_task(e.run())
        await asyncio.sleep(0.3)
        assert e.stage == "standby" and not e.bars
        await t
    asyncio.run(go())
    assert e.counts["bars"] == 48


def test_bad_data_stops_entries(root, tmp_path, registry, oracle_model):
    e = make(root, tmp_path, registry, oracle_model)
    e.warm()
    b = e.bars["BTCUSDT"]
    ts, p = b.index[-1] + feeds.B5, float(b.close.iloc[-1])
    bar = dict(open=p, high=p, low=p * 0.9, close=p * 0.92, volume=1.0, quote_volume=p, taker_buy_volume=0.5)
    e.handle(("bar", "BTCUSDT", ts, bar, True))
    assert not e.quality["BTCUSDT"]["ok"]
    force(e)
    assert not e.books[1].ex.positions()
    assert e.db.rows("SELECT 1 FROM incidents WHERE kind='data_quality'")


def test_observer_and_pause(root, tmp_path, registry, oracle_model):
    e = make(root, tmp_path, registry, oracle_model)
    e.warm()
    e.set_mode("OBSERVER")
    force(e)
    e.set_mode("PAPER")
    e.control("pause")
    force(e, "ETHUSDT")
    assert not e.books[1].ex.positions()
    for m in ("AUTONOMOUS_LIVE", "SUPERVISED_LIVE"):
        with pytest.raises(PermissionError):
            e.set_mode(m)
    assert e.mode == "PAPER"


def test_api(root, tmp_path, registry, oracle_model):
    e = make(root, tmp_path, registry, oracle_model, hours=1)
    H = {"x-alpha2": "1"}
    with TestClient(make_app(e, None, "correct horse"), client=("127.0.0.1", 5)) as c:
        for p in ("state", "decisions", "trades", "strategies", "incidents", "equity"):
            assert c.get(f"/api/{p}").status_code == 401, p
        assert c.post("/api/control", json={"action": "kill"}, headers=H).status_code == 401
        assert c.post("/api/login", json={"password": "correct horse"}).status_code == 403      # no anti-forgery header
        assert c.post("/api/login", json={"password": "x"}, headers=H).status_code == 401
        r = c.post("/api/login", json={"password": "correct horse"}, headers=H)
        assert r.status_code == 200 and "httponly" in r.headers["set-cookie"].lower() and "strict" in r.headers["set-cookie"].lower()
        for _ in range(200):
            if c.get("/api/state").status_code == 200:
                break
            import time; time.sleep(0.05)
        for p in ("state", "engines?symbol=ETHUSDT", "oracle", "candles?tf=5m", "candles?tf=15m", "candles?tf=1h", "candles?tf=4h", "liquidity", "decisions", "trades", "equity", "strategies", "incidents", "sizing", "setups?symbol=SOLUSDT", "setups/all", "leverage?lev=20"):
            r = c.get(f"/api/{p}")
            assert r.status_code == 200, (p, r.text[:200])
        assert c.get("/api/engines?symbol=../x").status_code == 404
        assert c.post("/api/mode", json={"mode": "AUTONOMOUS_LIVE"}, headers=H).status_code == 403
        assert c.post("/api/limits", json={"daily_loss": 0.5}, headers=H).status_code == 400
        assert c.post("/api/limits", json={"risk_per_trade": 0.001}, headers=H).json()["limits"]["risk_per_trade"] == 0.001
        assert c.post("/api/control", json={"action": "kill"}, headers=H).json()["killed"] is True
        far = {**H, "x-forwarded-for": "9.9.9.9"}
        for _ in range(8):
            c.post("/api/login", json={"password": "x"}, headers=far)
        assert c.post("/api/login", json={"password": "correct horse"}, headers=far).status_code == 429
        assert c.post("/api/login", json={"password": "correct horse"}, headers=H).status_code == 200       # the stranger is locked out, the owner is not


def test_live_and_replay_signals_agree(root, registry, oracle_model, tmp_path):
    """The engine sees 120 days; the backtest saw years. Signals must be the same."""
    from alpha2 import features
    from alpha2.strategies import BY_NAME
    b = synth(120000, seed=77, start="2025-01-01")
    full, tail = features.build(b, "4h"), features.build(b.iloc[-34560:], "4h")
    for n, p in (("kalman_trend", 0.02), ("trend_pullback", 15), ("ts_momentum", 90)):
        x, y = BY_NAME[n].fn(full, p).iloc[-90:], BY_NAME[n].fn(tail, p).iloc[-90:]
        assert (x != y).sum() <= 1, n
