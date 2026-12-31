"""Market data feeds. Both emit the same events:
  ("quote", symbol, bid, ask, ts_ms, extra)   ("range", symbol, open, high, low, ts_ms)
  ("bar", symbol, open_ts, bar, step_exchange) ("funding", symbol, ts, rate)
  ("metrics", symbol, frame)  ("bad", symbol, why)  ("evaluate", close_ts)
  ("forming", symbol, ts, (o, h, l, c, v)): the unfinished 5m candle, for display only
"""
from __future__ import annotations
import asyncio, json, random, time
from pathlib import Path
import httpx, pandas as pd, websockets
from .config import SYMBOLS
from .shield import Filters
from .tls import context

B5 = pd.Timedelta("5min")
COLS = ["open", "high", "low", "close", "volume", "quote_volume", "taker_buy_volume"]


def ms(ts):
    return int(ts.timestamp() * 1000)


class ReplayFeed:
    """Real recorded market data played through the live engine. Never presented as live."""
    kind = "replay"

    def __init__(self, root, start, end=None, delay=0.0):
        self.root, self.start, self.delay = Path(root), pd.Timestamp(start, tz="UTC"), delay
        self.end = pd.Timestamp(end, tz="UTC") if end else None
        self.name = f"Binance USD-M archive (replay from {self.start:%d %b %Y})"
        self.d = {s: tuple(pd.read_parquet(self.root / f"{s}_{k}.parquet") for k in ("5m", "funding", "metrics")) for s in SYMBOLS}
        self.at, self.done = self.start, False

    def resume(self, ts):
        self.start = max(self.start, ts)

    def history(self, s, n):
        b, f, m = self.d[s]
        return b[b.index < self.start][COLS].iloc[-n:], f[f.index <= self.start], m[m.index < self.start].iloc[-n:]

    def filters(self):
        return {}

    def age(self, q):
        return 0.0

    def status(self):
        return {"kind": "replay", "name": self.name, "at": str(self.at), "done": self.done, "delay": self.delay,
                "sources": [{"name": "Binance USD-M archive", "status": "finished" if self.done else "replaying", "metrics": "5m bars, taker volume, funding, open interest, long/short ratios", "latency_ms": None, "error": ""}]}

    async def events(self):
        idx = self.d[SYMBOLS[0]][0].index
        idx = idx[(idx >= self.start) & ((idx < self.end) if self.end is not None else True)]
        rec = {s: self.d[s][0][COLS].reindex(idx.union([idx[-1] + B5])) for s in SYMBOLS}
        arr = {s: r.to_numpy() for s, r in rec.items()}
        met = {s: self.d[s][2].reindex(idx) for s in SYMBOLS}
        fund = {s: self.d[s][1].last_funding_rate for s in SYMBOLS}
        for i, ts in enumerate(idx):
            self.at = close = ts + B5
            for s in SYMBOLS:
                if arr[s][i][0] == arr[s][i][0]:
                    yield ("bar", s, ts, dict(zip(COLS, map(float, arr[s][i]))), True)
                else:
                    yield ("bad", s, "bar missing in the archive")
                m = met[s].iloc[[i]].dropna(how="all")
                if len(m):
                    yield ("metrics", s, m)
                if close in fund[s].index:
                    yield ("funding", s, close, float(fund[s][close]))
                nx = arr[s][i + 1][0] if i + 1 < len(arr[s]) and arr[s][i + 1][0] == arr[s][i + 1][0] else arr[s][i][3]
                yield ("quote", s, float(nx), float(nx), ms(close), {"assumed": True})      # next traded price; costs are added by the exchange
            yield ("evaluate", close)
            if self.delay:
                await asyncio.sleep(self.delay)
        self.done = True


VENUES = {
    "futures": {"name": "Binance USD-M futures", "rest": "https://fapi.binance.com", "k": "/fapi/v1/klines", "info": "/fapi/v1/exchangeInfo", "depth": "/fapi/v1/depth",
                "ws": ["wss://fstream.binance.com/market/stream?streams=", "wss://fstream.binance.com/public/stream?streams="], "limit": 1500},
    "spot": {"name": "Binance spot (public data host)", "rest": "https://data-api.binance.vision", "k": "/api/v3/klines", "info": "/api/v3/exchangeInfo", "depth": "/api/v3/depth",
             "ws": ["wss://data-stream.binance.vision/stream?streams="], "limit": 1000},
}


def parse_klines(rows) -> pd.DataFrame:
    d = pd.DataFrame([[r[0], *map(float, (r[1], r[2], r[3], r[4], r[5], r[7], r[9]))] for r in rows], columns=["ts", *COLS])
    d["ts"] = pd.to_datetime(d.ts, unit="ms", utc=True)
    return d.set_index("ts")


class BinanceFeed:
    """Live public data: websocket first, REST repair for every gap. Needs no API key.
    Futures is preferred; if it is unreachable the spot host is used and derivatives are absent."""
    kind = "live"

    def __init__(self, root, venue="auto"):
        self.root, self.want, self.v = Path(root), venue, None
        self.http = httpx.Client(timeout=15, verify=context(), headers={"User-Agent": "alpha2-market-data"})
        self.src = {k: {"name": VENUES[k]["name"], "status": "not used", "metrics": "", "latency_ms": None, "error": ""} for k in VENUES}
        self.src["ref"] = {"name": "Coinbase (price cross-check)", "status": "not used", "metrics": "BTC, ETH and SOL last price", "latency_ms": None, "error": ""}
        self.weight, self.offset, self.reconnects, self.last_msg = 0, 0, 0, 0.0
        self.outage = False
        self.q: asyncio.Queue = asyncio.Queue(maxsize=20000)
        self.last_bar, self.liqs, self.div = {}, [], {}
        self.name = "not connected"

    def get(self, base, path, **p):
        """Backs off on rate limits and never hammers a failing host."""
        for i in range(4):
            t = time.time()
            try:
                r = self.http.get(base + path, params=p)
            except httpx.TransportError:                    # dropped connection or timeout
                if i == 3:
                    raise
                time.sleep(2 ** i)
                continue
            if r.status_code in (418, 429):
                time.sleep(min(60, int(r.headers.get("Retry-After", 2 ** (i + 1)))))
                continue
            if r.status_code >= 500:
                time.sleep(2 ** i)
                continue
            r.raise_for_status()
            self.weight = int(r.headers.get("x-mbx-used-weight-1m", 0) or 0)
            if self.v:
                self.src[self.v]["latency_ms"] = round((time.time() - t) * 1000)
            return r.json()
        raise RuntimeError(f"{path} kept failing")

    def pick(self):
        for v in (["futures", "spot"] if self.want == "auto" else [self.want]):
            try:
                c = VENUES[v]
                srv = self.get(c["rest"], c["k"].replace("klines", "time"))["serverTime"]
                self.offset = srv - int(time.time() * 1000)
                self.v, self.name = v, c["name"]
                self.src[v].update(status="connected", metrics="bars, trades, order book" + (", mark price, funding, liquidations, open interest" if v == "futures" else ""))
                return
            except Exception as e:
                code = getattr(getattr(e, "response", None), "status_code", 0)
                self.src[v].update(status="unreachable", error="Binance does not serve futures data to this server's location" if code == 451 else str(e)[:160])
        raise RuntimeError("No live market data source is reachable")

    def klines(self, s, start_ms, end_ms):
        c, out, t = VENUES[self.v], [], start_ms
        while t < end_ms:
            r = self.get(c["rest"], c["k"], symbol=s, interval="5m", startTime=t, limit=c["limit"])
            if not r:
                break
            out += r
            t = r[-1][0] + 300_000
            if self.weight > 1500:
                time.sleep(20)
        closed = [x for x in out if x[6] < end_ms]
        return parse_klines(closed) if closed else pd.DataFrame(columns=COLS, index=pd.DatetimeIndex([], tz="UTC"), dtype=float)

    def history(self, s, n):
        if not self.v:
            self.pick()
        now = int(time.time() * 1000) + self.offset
        first = (now // 300_000 - n) * 300_000
        b = self.klines(s, first, now)
        self.last_bar[s] = b.index[-1]
        f = m = pd.DataFrame()
        if self.v == "futures":
            base = VENUES["futures"]["rest"]
            f, m = pd.DataFrame({"last_funding_rate": []}, index=pd.DatetimeIndex([], tz="UTC")), pd.DataFrame(columns=METRICS, index=pd.DatetimeIndex([], tz="UTC"), dtype=float)
            try:                                    # useful but not essential: prices alone are enough to run
                r = self.get(base, "/fapi/v1/fundingRate", symbol=s, limit=1000)
                f = pd.DataFrame({"last_funding_rate": [float(x["fundingRate"]) for x in r]}, index=pd.to_datetime([x["fundingTime"] for x in r], unit="ms", utc=True).floor("min"))
                m = self._metrics(s, 29 * 24)
            except Exception as e:
                self.src["futures"]["error"] = f"derivatives history: {e}"[:160]
        else:
            f, m = pd.DataFrame({"last_funding_rate": []}, index=pd.DatetimeIndex([], tz="UTC")), pd.DataFrame(columns=METRICS, index=pd.DatetimeIndex([], tz="UTC"), dtype=float)
        return b, f, m

    def _metrics(self, s, hours):
        """Hourly history is enough: features sample these at 1h and 4h closes."""
        out = []
        for path, k, col in (("openInterestHist", "sumOpenInterest", METRICS[0]), ("globalLongShortAccountRatio", "longShortRatio", METRICS[1]), ("topLongShortPositionRatio", "longShortRatio", METRICS[2])):
            rows, end = [], None
            while len(rows) < hours:
                p = dict(symbol=s, period="1h" if hours > 24 else "5m", limit=500, **({"endTime": end} if end else {}))
                r = self.get(VENUES["futures"]["rest"], f"/futures/data/{path}", **p)
                if not r:
                    break
                rows = r + rows
                end = r[0]["timestamp"] - 1
                if len(r) < 500 or hours <= 24:
                    break
            out.append(pd.Series([float(x[k]) for x in rows], index=pd.to_datetime([x["timestamp"] for x in rows], unit="ms", utc=True), name=col))
        d = pd.concat([x[~x.index.duplicated()] for x in out], axis=1).sort_index()
        return d.resample("5min").ffill(limit=11)

    def filters(self):
        if self.v == "spot":        # the paper account models perpetuals; spot order minimums would flatter small accounts
            return {}
        try:
            info = self.get(VENUES[self.v]["rest"], VENUES[self.v]["info"])
            out = {}
            for x in info["symbols"]:
                if x["symbol"] in SYMBOLS:
                    f = {y["filterType"]: y for y in x["filters"]}
                    mn = f.get("MIN_NOTIONAL") or f.get("NOTIONAL") or {}
                    out[x["symbol"]] = Filters(float(f["PRICE_FILTER"]["tickSize"]), float(f["LOT_SIZE"]["stepSize"]), float(mn.get("notional") or mn.get("minNotional") or 5), "exchange")
            return out
        except Exception as e:
            self.src[self.v]["error"] = f"filters: {e}"[:160]
            return {}

    def age(self, q):
        return time.time() - q["wall"]

    def status(self):
        return {"kind": "live", "name": self.name, "at": str(pd.Timestamp.now("UTC")), "done": False, "delay": 0, "used_weight": self.weight, "clock_offset_ms": self.offset, "reconnects": self.reconnects,
                "seconds_since_message": round(time.time() - self.last_msg, 1) if self.last_msg else None, "divergence_bps": self.div, "liquidations": self.liqs[-50:], "sources": list(self.src.values())}

    async def _ws(self, url):
        back = 1
        while True:
            try:
                async with websockets.connect(url, ssl=context(), ping_interval=20, ping_timeout=20, max_queue=4096) as w:
                    back = 1
                    async for raw in w:
                        self.last_msg = time.time()
                        await self.q.put(json.loads(raw))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.reconnects += 1
                self.outage = True
                self.src[self.v]["error"] = f"stream: {e!r}"[:160]
                await asyncio.sleep(back + random.random())
                back = min(60, back * 2)

    async def _side(self):
        """Slow polls: derivatives metrics and an independent reference price."""
        while True:
            if self.v == "futures":
                for s in SYMBOLS:
                    try:
                        await self.q.put({"metrics": (s, await asyncio.to_thread(self._metrics, s, 2))})
                    except Exception as e:
                        self.src["futures"]["error"] = f"metrics: {e}"[:160]
            for s in SYMBOLS[:3]:
                try:
                    t = time.time()
                    r = await asyncio.to_thread(self.http.get, f"https://api.exchange.coinbase.com/products/{s[:3]}-USD/ticker")
                    r.raise_for_status()
                    self.src["ref"].update(status="connected", latency_ms=round((time.time() - t) * 1000), error="")
                    await self.q.put({"ref": (s, float(r.json()["price"]))})
                except Exception as e:
                    self.src["ref"].update(status="unreachable", error=str(e)[:160])
            await asyncio.sleep(60)

    async def events(self):
        c = VENUES[self.v]
        lo = [s.lower() for s in SYMBOLS]
        mk = [f"{s}@kline_5m" for s in lo] + [f"{s}@aggTrade" for s in lo]
        pub = [f"{s}@depth20@{'500' if self.v == 'futures' else '1000'}ms" for s in lo]
        if self.v == "futures":
            mk += [f"{s}@markPrice" for s in lo] + [f"{s}@forceOrder" for s in lo]
            urls = [c["ws"][0] + "/".join(mk), c["ws"][1] + "/".join(pub)]
        else:
            urls = [c["ws"][0] + "/".join(mk + pub)]
        tasks = [asyncio.create_task(self._ws(u)) for u in urls] + [asyncio.create_task(self._side())]
        path, last_q, closed, nextf, mid = {}, {}, {}, {}, {}
        try:
            while True:
                try:
                    msg = await asyncio.wait_for(self.q.get(), 2)
                except asyncio.TimeoutError:
                    msg = None
                now = int(time.time() * 1000) + self.offset
                if msg and "metrics" in msg:
                    yield ("metrics", *msg["metrics"])
                elif msg and "ref" in msg:
                    s, px = msg["ref"]
                    if s in mid:
                        self.div[s] = (mid[s] / px - 1) * 1e4
                        if abs(self.div[s]) > 100:
                            yield ("bad", s, f"price differs from Coinbase by {self.div[s]:.0f} bps")
                elif msg:
                    st, d = msg["stream"], msg["data"]
                    s, kind = st.split("@")[0].upper(), st.split("@")[1]
                    if kind == "aggTrade":
                        p = float(d["p"])
                        o, h, l = path.get(s, (p, p, p))
                        path[s] = (o, max(h, p), min(l, p))
                    elif kind.startswith("depth"):
                        bids = [(float(a), float(b)) for a, b in (d.get("b") or d.get("bids"))]
                        asks = [(float(a), float(b)) for a, b in (d.get("a") or d.get("asks"))]
                        if bids and asks and bids[0][0] < asks[0][0]:
                            mid[s] = (bids[0][0] + asks[0][0]) / 2
                            yield ("quote", s, bids[0][0], asks[0][0], now, {"bids": bids, "asks": asks})
                            if s in path:
                                yield ("range", s, *path.pop(s), now)      # trades since the last book update trigger stops
                    elif kind.startswith("markPrice"):
                        nf = int(d["T"])
                        if s in nextf and nf > nextf[s][0]:
                            yield ("funding", s, pd.Timestamp(nextf[s][0], unit="ms", tz="UTC"), nextf[s][1])
                        nextf[s] = (nf, float(d["r"]))
                    elif kind == "forceOrder":
                        o = d["o"]
                        self.liqs = (self.liqs + [{"ts": o["T"], "symbol": s, "side": "long" if o["S"] == "SELL" else "short", "price": float(o["ap"]), "usd": float(o["ap"]) * float(o["q"])}])[-200:]
                    elif kind.startswith("kline") and not d["k"]["x"]:
                        k = d["k"]
                        yield ("forming", s, pd.Timestamp(k["t"], unit="ms", tz="UTC"), tuple(float(k[x]) for x in ("o", "h", "l", "c", "v")))
                    elif kind.startswith("kline"):
                        k = d["k"]
                        ts = pd.Timestamp(k["t"], unit="ms", tz="UTC")
                        if ts == self.last_bar[s] + B5:
                            self.last_bar[s] = ts
                            closed.setdefault(ts, set()).add(s)
                            yield ("bar", s, ts, dict(zip(COLS, (float(k[x]) for x in ("o", "h", "l", "c", "v", "q", "V")))), False)
                # any closed bar the stream did not deliver is fetched over REST after four seconds
                due = pd.Timestamp((now - 4000) // 300_000 * 300_000, unit="ms", tz="UTC") - B5
                for s in SYMBOLS:
                    if self.last_bar[s] < due and time.time() - last_q.get(s, 0) > 5:
                        last_q[s] = time.time()
                        try:
                            r = await asyncio.to_thread(self.klines, s, ms(self.last_bar[s] + B5), now)
                            for ts, b in r.iterrows():
                                if ts == self.last_bar[s] + B5:
                                    self.last_bar[s] = ts
                                    closed.setdefault(ts, set()).add(s)
                                    yield ("bar", s, ts, b.to_dict(), self.outage)     # after an outage the bar itself must trigger stops
                        except Exception as e:
                            yield ("bad", s, f"bar repair failed: {e}"[:140])
                if self.outage and time.time() - self.last_msg < 5 and all(b >= due for b in self.last_bar.values()):
                    self.outage = False
                for ts in sorted(closed):
                    if len(closed[ts]) == len(SYMBOLS) or now > ms(ts + 2 * B5) - 270_000:
                        del closed[ts]
                        yield ("evaluate", ts + B5)
        finally:
            for t in tasks:
                t.cancel()


METRICS = ["sum_open_interest", "count_long_short_ratio", "sum_toptrader_long_short_ratio"]
