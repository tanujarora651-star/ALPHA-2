"""Read-only endpoints for the signals screen. There is no POST here: nothing on this screen can change the bot."""
from __future__ import annotations
from fastapi import HTTPException
from ..config import SYMBOLS
from . import model as M, stress


def add(app, desk, why, auth, clean):
    def need(symbol=None):
        if desk is None:
            raise HTTPException(503, why)
        if symbol is not None and symbol not in SYMBOLS:
            raise HTTPException(404, "unknown symbol")
        if symbol is not None and (desk.stage in ("starting", "standby") or symbol not in desk.m1):
            raise HTTPException(503, desk.problems(symbol)[0])
        return desk

    @app.get("/api/signals", dependencies=auth)
    def signals():
        return clean(desk.snapshot()) if desk else {"available": False, "why": why}

    @app.get("/api/signals/candles", dependencies=auth)
    def candles(symbol: str = "BTCUSDT", tf: str = "5m"):
        if tf not in M.MIN:
            raise HTTPException(400, "timeframe")
        return clean(need(symbol).candles(symbol, tf))

    @app.get("/api/signals/journal", dependencies=auth)
    def journal(symbol: str = "", mode: str = "", status: str = "", limit: int = 100, before: int = 0):
        return clean(need().journal(symbol, mode, status, limit, before))

    @app.get("/api/signals/decisions", dependencies=auth)
    def decisions(symbol: str = "", limit: int = 60):
        return clean(need().decisions(symbol, limit))

    @app.get("/api/signals/evidence", dependencies=auth)
    def evidence():
        d = need()
        fw = d.forward()
        pr = d.proofs(fw)
        fam = {k: {**{x: y for x, y in v.items() if x != "r_sample"}, "forward": fw[k], "proof": pr[k], "note": {**M.FAMILIES, **M.BASELINES}[k.split("|")[0]][1]} for k, v in d.ev["families"].items()}
        return clean({**{k: d.ev[k] for k in ("data", "tested", "train_from", "trials", "new_trials", "costs", "gates", "forward_gates", "created", "rules")}, "since": d.since, "families": fam})

    @app.get("/api/signals/replay", dependencies=auth)
    def replay(id: str):
        r = need().replay(id)
        if r is None:
            raise HTTPException(404, "unknown setup")
        return clean(r)

    @app.get("/api/signals/stress", dependencies=auth)
    def what_if(symbol: str = "BTCUSDT", equity: float = 1000, leverage: float = 50, stop_pct: float = 0.5, reward: float = 2, trades: int = 5, share: float = 1.0):
        if not (10 <= equity <= 1e7 and 1 <= leverage <= 125 and 0.05 <= stop_pct <= 20 and 0.5 <= reward <= 10 and 1 <= trades <= 50 and 0.01 <= share <= 1):
            raise HTTPException(400, "One of the numbers is out of range")
        d = need(symbol)
        try:
            return clean({"symbol": symbol, "leverage": leverage, **stress.calculate([d.m1[symbol][k].to_numpy() for k in ("open", "high", "low", "close")], equity, leverage, stop_pct, reward, trades, share)})
        except ValueError as e:
            raise HTTPException(400, str(e))
