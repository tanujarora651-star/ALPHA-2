"""Live adapter against a scripted exchange: message formats follow Binance's documentation."""
import asyncio, json, time
import httpx, pandas as pd, pytest
from alpha2 import feeds
from alpha2.config import SYMBOLS


def kl(t, p=100.0):
    return [t, str(p), str(p + 1), str(p - 1), str(p), "10", t + 299_999, "1000", 5, "4", "400", "0"]


def handler(calls, block=()):
    def h(r):
        calls.append(r.url.path)
        if any(b in r.url.host for b in block):
            return httpx.Response(451)
        if r.url.path.endswith("time"):
            return httpx.Response(200, json={"serverTime": int(time.time() * 1000) + 1500})
        if r.url.path.endswith("klines"):
            t = -(-int(r.url.params["startTime"]) // 300_000) * 300_000
            now, out = int(time.time() * 1000) + 1500, []
            while t <= now and len(out) < 1000:
                out.append(kl(t)); t += 300_000
            return httpx.Response(200, json=out)
        return httpx.Response(200, json=[])
    return h


def feed(calls, tmp_path, **k):
    f = feeds.BinanceFeed(tmp_path)
    f.http = httpx.Client(transport=httpx.MockTransport(handler(calls, **k)))
    return f


def test_falls_back_to_spot_and_only_returns_closed_bars(tmp_path):
    calls = []
    f = feed(calls, tmp_path, block=("fapi",))
    b, fu, m = f.history("BTCUSDT", 2500)
    assert f.v == "spot" and f.src["futures"]["status"] == "unreachable"
    assert len(b) in (2499, 2500) and b.index.is_unique and (b.index.to_series().diff().dropna() == feeds.B5).all()
    assert b.index[-1] + feeds.B5 <= pd.Timestamp.now("UTC") + pd.Timedelta("2s")


def test_rate_limit_backs_off(tmp_path, monkeypatch):
    slept, n = [], [0]
    monkeypatch.setattr(feeds.time, "sleep", slept.append)
    f = feeds.BinanceFeed(tmp_path)
    def h(r):
        n[0] += 1
        return httpx.Response(429, headers={"Retry-After": "7"}) if n[0] < 3 else httpx.Response(200, json={"ok": 1})
    f.http = httpx.Client(transport=httpx.MockTransport(h))
    assert f.get("https://x.test", "/y") == {"ok": 1} and slept == [7, 7]


def test_stream_messages(tmp_path, monkeypatch):
    calls = []
    f = feed(calls, tmp_path, block=("fapi", "coinbase"))
    for s in SYMBOLS:
        f.history(s, 50)
    t = int((f.last_bar["BTCUSDT"] + feeds.B5).timestamp() * 1000)
    msgs = [{"stream": "btcusdt@aggTrade", "data": {"p": "101"}}, {"stream": "btcusdt@aggTrade", "data": {"p": "95"}},
            {"stream": "btcusdt@depth20@1000ms", "data": {"bids": [["99", "1"]], "asks": [["100", "2"]]}},
            {"stream": "ethusdt@depth20@1000ms", "data": {"bids": [["101", "1"]], "asks": [["100", "2"]]}}]         # crossed book: ignored
    for s in SYMBOLS:
        msgs.append({"stream": f"{s.lower()}@kline_5m", "data": {"k": {"t": t, "x": True, "o": "1", "h": "2", "l": "1", "c": "2", "v": "3", "q": "4", "V": "1"}}})

    async def go():
        async def ws(url):
            f.last_msg = time.time()
            for m in msgs:
                await f.q.put(m)
        monkeypatch.setattr(f, "_ws", ws)
        out = []
        async for e in f.events():
            out.append(e)
            if e[0] == "evaluate":
                return out
    ev = asyncio.run(asyncio.wait_for(go(), 20))
    k = [e[0] for e in ev]
    assert [e for e in ev if e[0] == "range"] == [("range", "BTCUSDT", 101.0, 101.0, 95.0, pytest.approx(time.time() * 1000, abs=20000))]
    assert k.count("bar") == 4 and k.count("quote") == 1 and k[-1] == "evaluate"


def futures_handler(fail=()):
    """Every futures endpoint the bot calls, answering in the documented shapes."""
    now = lambda: int(time.time() * 1000)

    def h(r):
        p, q = r.url.path, r.url.params
        if any(x in p for x in fail):
            return httpx.Response(400, json={"code": -1130, "msg": "parameter 'endTime' is invalid."})
        if p.endswith("/time"):
            return httpx.Response(200, json={"serverTime": now()})
        if p.endswith("klines"):
            t = -(-int(q["startTime"]) // 300_000) * 300_000
            out = []
            while t <= now() and len(out) < 1500:
                out.append(kl(t, 100 + (t // 300_000 * 7919 % 100) / 200)); t += 300_000
            return httpx.Response(200, json=out)
        if p.endswith("fundingRate"):
            b = now() // 28_800_000 * 28_800_000
            return httpx.Response(200, json=[{"symbol": q["symbol"], "fundingTime": b - i * 28_800_000 + 3, "fundingRate": "0.0001", "markPrice": "1"} for i in range(300)][::-1])
        if "/futures/data/" in p:
            step = {"1h": 3_600_000, "5m": 300_000}[q["period"]]
            end = min(int(q.get("endTime", now())), now()) // step * step
            old = now() - 30 * 86_400_000
            ts = [end - i * step for i in range(int(q["limit"])) if end - i * step > old][::-1]
            return httpx.Response(200, json=[{"symbol": q["symbol"], "sumOpenInterest": "1000.5", "sumOpenInterestValue": "1", "longShortRatio": "1.5", "longAccount": "0.6", "timestamp": t} for t in ts])
        if p.endswith("exchangeInfo"):
            return httpx.Response(200, json={"symbols": [{"symbol": s, "filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.10"}, {"filterType": "LOT_SIZE", "stepSize": "0.001"}, {"filterType": "MIN_NOTIONAL", "notional": "50"}]} for s in SYMBOLS]})
        return httpx.Response(404)
    return h


@pytest.mark.parametrize("fail", [(), ("openInterestHist",), ("fundingRate", "futures/data"), ("exchangeInfo",)])
def test_engine_starts_on_futures(tmp_path, registry, oracle_model, fail):
    """The whole start-up on futures data, with and without the optional endpoints."""
    from alpha2.engine import Engine
    f = feeds.BinanceFeed(tmp_path)
    f.http = httpx.Client(transport=httpx.MockTransport(futures_handler(fail)))
    e = Engine(tmp_path / "s", registry, oracle_model, f)
    e.warm()
    assert f.v == "futures" and e.stage == "scanning"
    s = e.snapshot()
    json.dumps(s, default=float)
    e.engines("BTCUSDT")
    if not fail:
        assert e.F["BTCUSDT", "1h"].funding.iloc[-1] == pytest.approx(1e-4) and s["markets"][0]["filters"]["source"] == "exchange"
        e.handle(("metrics", "BTCUSDT", f._metrics("BTCUSDT", 2)))
        e.handle(("funding", "BTCUSDT", e.bars["BTCUSDT"].index[-1], 0.0002))
        e.refresh("BTCUSDT", ("1h", "4h"))


def test_start_retries_until_the_exchange_answers(tmp_path, registry, oracle_model, monkeypatch):
    from alpha2 import engine
    e = engine.Engine(tmp_path / "s", registry, oracle_model, feeds.BinanceFeed(tmp_path))
    tries, real = [], asyncio.sleep

    def warm():
        tries.append(1)
        if len(tries) < 3:
            raise RuntimeError("No live market data source is reachable")

    async def none():
        return
        yield
    monkeypatch.setattr(e, "warm", warm)
    monkeypatch.setattr(e.feed, "events", none)
    monkeypatch.setattr(engine.asyncio, "sleep", lambda s: real(0))
    asyncio.run(e.run())
    assert len(tries) == 3 and e.start_error == ""


def test_tls_checks_stay_on():
    import ssl
    from alpha2.tls import context
    c = context()
    assert c.verify_mode == ssl.CERT_REQUIRED and c.check_hostname
