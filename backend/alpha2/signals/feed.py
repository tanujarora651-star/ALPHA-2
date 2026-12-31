"""Live 1-minute candles, order book and trades from Binance's public endpoints. No API key.

Same connection, back-off and venue rules as the main bot's feed, but a separate connection, so a fault here
cannot touch the bot. Emits ("bar", symbol, open_ts, bar) once per closed minute, in order, with gaps repaired."""
from __future__ import annotations
import asyncio, time
from collections import deque
import pandas as pd
from ..config import SYMBOLS
from ..feeds import BinanceFeed, VENUES, parse_klines
from .model import COLS

M1 = pd.Timedelta("1min")
ms = lambda t: int(t.timestamp() * 1000)


class MinuteFeed(BinanceFeed):
    def __init__(self, root=".", venue="auto"):
        super().__init__(root, venue)
        self.book, self.tape, self.forming, self.rate, self.ref = {}, {s: deque() for s in SYMBOLS}, {}, {}, {}

    def klines(self, s, start_ms, end_ms):
        c, out, t = VENUES[self.v], [], start_ms
        while t < end_ms:
            r = self.get(c["rest"], c["k"], symbol=s, interval="1m", startTime=t, limit=c["limit"])
            if not r:
                break
            out += r
            t = r[-1][0] + 60_000
            if self.weight > 1200:                          # the bot shares this address's allowance
                time.sleep(20)
        closed = [x for x in out if x[6] < end_ms]
        return parse_klines(closed)[COLS] if closed else pd.DataFrame(columns=COLS, index=pd.DatetimeIndex([], tz="UTC"), dtype=float)

    def clock(self):
        return int(time.time() * 1000) + self.offset

    def load(self, s, minutes):
        if not self.v:
            self.pick()
        now = self.clock()
        b = self.klines(s, (now // 60_000 - minutes) * 60_000, now)
        self.last_bar[s] = b.index[-1]
        return b

    async def _side(self):
        while True:
            for s in SYMBOLS[:3]:
                try:
                    r = await asyncio.to_thread(self.http.get, f"https://api.exchange.coinbase.com/products/{s[:3]}-USD/ticker")
                    r.raise_for_status()
                    self.ref[s] = (float(r.json()["price"]), time.time())
                    self.src["ref"].update(status="connected", error="")
                except Exception as e:
                    self.src["ref"].update(status="unreachable", error=str(e)[:160])
            await asyncio.sleep(30)

    def take(self, st, d):
        """Store one stream message. Returns a closed bar if it carried one."""
        s, kind = st.split("@")[0].upper(), st.split("@")[1]
        if kind == "aggTrade":
            q = self.tape[s]
            q.append((d["T"], float(d["p"]) * float(d["q"]) * (-1 if d["m"] else 1)))      # m: the buyer was waiting, so the seller hit the market
            while q and q[0][0] < d["T"] - 60_000:
                q.popleft()
        elif kind.startswith("depth"):
            b, a = ([(float(x), float(y)) for x, y in (d.get(k[0]) or d.get(k))] for k in ("bids", "asks"))
            if b and a and b[0][0] < a[0][0]:
                self.book[s] = {"bid": b[0][0], "ask": a[0][0], "bid_usd": sum(x * y for x, y in b), "ask_usd": sum(x * y for x, y in a), "wall": time.time()}
        elif kind.startswith("markPrice"):
            self.rate[s] = float(d["r"])
        elif kind.startswith("kline"):
            k = d["k"]
            ts = pd.Timestamp(k["t"], unit="ms", tz="UTC")
            if not k["x"]:
                self.forming[s] = (ts, *(float(k[x]) for x in ("o", "h", "l", "c", "v")))
            elif ts == self.last_bar[s] + M1:
                return s, ts, dict(zip(COLS, (float(k[x]) for x in ("o", "h", "l", "c", "v", "q", "V"))))

    async def events(self):
        c, lo, fut = VENUES[self.v], [s.lower() for s in SYMBOLS], self.v == "futures"
        mk = [f"{s}@{k}" for s in lo for k in ("kline_1m", "aggTrade", *(("markPrice",) if fut else ()))]
        pub = [f"{s}@depth20@{'500' if fut else '1000'}ms" for s in lo]
        urls = [c["ws"][0] + "/".join(mk), c["ws"][1] + "/".join(pub)] if fut else [c["ws"][0] + "/".join(mk + pub)]
        tasks, asked = [asyncio.create_task(self._ws(u)) for u in urls] + [asyncio.create_task(self._side())], {}
        try:
            while True:
                try:
                    m = await asyncio.wait_for(self.q.get(), 1)
                except asyncio.TimeoutError:
                    m = None
                got = self.take(m["stream"], m["data"]) if m else None
                if got:
                    self.last_bar[got[0]] = got[1]
                    yield ("bar", *got)
                due = pd.Timestamp((self.clock() - 4000) // 60_000 * 60_000, unit="ms", tz="UTC") - M1
                for s in SYMBOLS:                           # a minute the stream did not deliver is fetched after four seconds
                    if self.last_bar[s] < due and time.time() - asked.get(s, 0) > 5:
                        asked[s] = time.time()
                        try:
                            for ts, b in (await asyncio.to_thread(self.klines, s, ms(self.last_bar[s] + M1), self.clock())).iterrows():
                                if ts == self.last_bar[s] + M1:
                                    self.last_bar[s] = ts
                                    yield ("bar", s, ts, b.to_dict())
                        except Exception as e:
                            self.src[self.v]["error"] = f"minute repair: {e}"[:160]
        finally:
            for t in tasks:
                t.cancel()
