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
