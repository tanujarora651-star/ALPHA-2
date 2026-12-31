"""What each strategy in use says about one market right now, in chart coordinates.

Nothing here can place an order. Levels come from the strategy's own rules on closed
candles, and a signal the bot did not trade is labelled as not traded."""
from __future__ import annotations
import json
import numpy as np, pandas as pd
from .config import TF_MIN
from .position import Position
from .strategies import BY_NAME


def _cross(label, v, lim, fmt):
    if not np.isfinite(v):
        return [{"text": f"{label} has no value yet", "ok": False}]
    if abs(v) <= lim:
        return [{"text": f"{label} is {v:{fmt}}. A signal needs it to cross above +{lim:g} or below -{lim:g}", "ok": False}]
    return [{"text": f"{label} is {v:{fmt}}, already {'above +' if v > 0 else 'below -'}{lim:g}", "ok": True},
            {"text": "Only a fresh crossing counts, so this move is too old to enter", "ok": False}]


def checks(name, f, p):
    """The entry rule in words, with the current reading of every part."""
    r = f.iloc[-1]
    if name == "kalman_trend":
        return _cross("Filtered trend slope", float(r.kslope), p, "+.3f")
    if name == "ts_momentum":
        return _cross(f"Momentum over {p} candles", float(r[f"mom{p}"] / (r.atr_pct * np.sqrt(p))), 0.5, "+.2f")
    if name == "trend_pullback":
        up, dn = r.ema20 > r.ema50 > r.ema200, r.ema20 < r.ema50 < r.ema200
        s = 1 if up or (not dn and r.ema50 > r.ema200) else -1
        return [{"text": f"Averages of 20, 50 and 200 candles in order for a {'rise' if s > 0 else 'fall'}", "ok": bool(up or dn)},
                {"text": f"Trend strength (ADX) is {r.adx:.0f}, needs more than {p:g}", "ok": bool(r.adx > p)},
                {"text": "Price dipped through the 20-candle average and closed back above it" if s > 0 else "Price rose through the 20-candle average and closed back below it",
                 "ok": bool(r.low < r.ema20 < r.close if s > 0 else r.high > r.ema20 > r.close)},
                {"text": f"The candle closed {'up' if s > 0 else 'down'}", "ok": bool((r.close - r.open) * s > 0)}]
    return [{"text": "Its entry rule was not met on the last closed candle", "ok": False}]


def _play(b, t0, side, atr, ex, tf, costs):
    """Follow one signal with the shared exit rules. Same steps as the backtest, before funding."""
    w = b[b.index >= t0]
    if not len(w) or w.index[0] != t0:
        return None
    entry = float(w.open.iloc[0])
    p, hold, gross, out, last = Position(side, entry, ex.stop_atr * atr, atr, ex), pd.Timedelta(minutes=ex.max_bars * TF_MIN[tf]), 0.0, 0.0, None
    for ts, o, h, l, c in zip(w.index, w.open, w.high, w.low, w.close):
        end, got = ts + pd.Timedelta("5min"), p.step(o, h, l)
        if p.remaining > 1e-9 and end - t0 >= hold:
            got.append(("time", c, p.remaining))
            p.remaining = 0.0
        for why, px, q in got:
            gross, out, last = gross + side * (px - entry) * q, out + px * q, why
        if p.remaining <= 1e-9:
            cost = (entry + out) * (costs.taker + costs.slippage)
            return {"entry": entry, "stop": p.stop, "tps": list(p.tps), "hit": p.hit, "closed": end, "why": last, "net_r": (gross - cost) / p.risk}
        p.stop = p.desired_stop()
    return {"entry": entry, "stop": p.stop, "tps": list(p.tps), "hit": p.hit, "closed": None}


def latest(eng, s):
    out, ms = [], lambda t: int(t.timestamp() * 1000)
    b = eng.bars[s]
    done = b.index[-1] + pd.Timedelta("5min")
    trades = [json.loads(r["body"]) for r in eng.db.rows("SELECT body FROM trades WHERE symbol=? AND status='OPEN'", s)]
    for st in eng.tradable:
        tf, fam = st["tf"], BY_NAME[st["name"]]
        f = eng.F[s, tf]
        f = f[f.close_ts <= done]
        nxt = done.floor(f"{TF_MIN[tf]}min") + pd.Timedelta(minutes=TF_MIN[tf])
        x = {"strategy": st["name"], "timeframe": tf, "proof": st["status"], "next_check": ms(nxt), "checks": checks(st["name"], f, st["param"]), "state": "none"}
        out.append(x)
        t = next((t for t in trades if t["strategy"] == st["name"]), None)
        if t:
            x.update(state="position", side=t["side"], opened=t["opened"], entry=t["entry"], stop=t["stop"], first_stop=t.get("initial_stop", t["stop"]), tps=[p["price"] for p in t["tps"]], hit=t["hit"], note=f"Open paper trade in the {t.get('book', 'challenger')} account")
            continue
        sig = fam.fn(f, st["param"]).to_numpy()
        i = np.flatnonzero(sig)
        if not len(i):
            continue
        i = int(i[-1])
        side, atr, t0 = int(sig[i]), float(f.atr.iloc[i]), f.close_ts.iloc[i]
        if not atr > 0:
            continue
        r = _play(b, t0, side, atr, fam.exit, tf, eng.costs)
        if r is None:                                        # the first 5m candle after the signal is still forming
            e = float(f.close.iloc[i])
            k = fam.exit.stop_atr * atr
            r = {"entry": e, "stop": e - side * k, "tps": [e + side * n * k for n in fam.exit.tps_r], "hit": 0, "closed": None}
        x.update(side=side, opened=ms(t0), entry=r["entry"], stop=r["stop"], first_stop=r["entry"] - side * fam.exit.stop_atr * atr, tps=r["tps"], hit=r["hit"])
        if (s, st["name"]) in eng.pending:
            x.update(state="waiting", note="New signal. The bot is reviewing it")
        elif r["closed"] is not None:
            x.update(state="closed", closed=ms(r["closed"]), net_r=r["net_r"], why=r["why"])
        else:
            d = next((d for d in eng.db.rows("SELECT book, verdict, reason, body FROM decisions WHERE symbol=? AND strategy=? ORDER BY id DESC LIMIT 12", s, st["name"])
                      if d["book"] == "challenger" and json.loads(d["body"])["signal_ts"] == ms(t0)), None)
            x.update(state="running", note=f"Not traded. {d['reason']}" if d and d["verdict"] == "REJECT" else "Not traded now. The paper trade from this signal has already closed" if d and d["verdict"] == "APPROVE" else "Not traded. The bot was not running when this signal came")
    return out
