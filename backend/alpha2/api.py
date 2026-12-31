"""HTTP API and static app. All data endpoints need a session; nothing here can bypass the risk engine."""
from __future__ import annotations
import asyncio, hashlib, hmac, json, math, os, secrets, time
from contextlib import asynccontextmanager
from pathlib import Path
import numpy as np, pandas as pd
from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from . import setups, shield
from .config import SYMBOLS
from .engine import Engine
from .signals import api as signals_api

COOKIE, TTL = "alpha2_session", 7 * 86400
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


def clean(o):
    """JSON without NaN or infinity."""
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set)):
        return [clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return float(o) if math.isfinite(o) else None
    if isinstance(o, np.integer):
        return int(o)
    return bool(o) if isinstance(o, np.bool_) else o


def set_password(db, pw):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1)
    db.put("password", {"salt": salt.hex(), "hash": h.hex()})


def make_app(eng: Engine, web: Path | None = None, password: str | None = None, desk=None, desk_why: str = "The signals desk is switched off") -> FastAPI:
    if password:
        set_password(eng.db, password)
    elif not eng.db.get("password"):
        pw = secrets.token_urlsafe(9)
        set_password(eng.db, pw)
        print(f"\n  ALPHA 2 password (shown once): {pw}\n", flush=True)
    fails: list[tuple[float, str]] = []
    page = web / "index.html" if web else None
    build = hashlib.sha256(page.read_bytes()).hexdigest()[:12] if page and page.exists() else ""     # an open page reloads itself after an update

    @asynccontextmanager
    async def life(app):
        task = asyncio.create_task(guarded())
        side = asyncio.create_task(desk.run()) if desk and desk.feed else None      # separate: a desk fault never reaches the engine
        yield
        task.cancel()
        side and side.cancel()
        eng.db.drop_lease()

    async def guarded():
        try:
            await eng.run()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            app.state.fault = repr(e)
            print("ENGINE STOPPED:", repr(e), flush=True)
            os.environ.get("ALPHA2_EXIT_ON_FAULT") and os._exit(3)      # lets the service manager restart it

    app = FastAPI(title="ALPHA 2", docs_url=None, redoc_url=None, openapi_url=None, lifespan=life)
    app.state.fault = ""

    @app.middleware("http")
    async def headers(req: Request, nxt):
        if req.method == "POST" and req.headers.get("x-alpha2") != "1":
            return JSONResponse({"detail": "missing header"}, 403)       # blocks cross-site form posts
        r = await nxt(req)
        r.headers.update({"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"})
        if req.url.path.startswith("/api"):
            r.headers["Cache-Control"] = "no-store"
        return r

    def tok(t):
        return hashlib.sha256(t.encode()).hexdigest()

    def auth(req: Request):
        t = req.cookies.get(COOKIE)
        if not t or (eng.db.get("sessions") or {}).get(tok(t), 0) < time.time():
            raise HTTPException(401, "sign in")

    def ready():
        if app.state.fault:
            raise HTTPException(503, f"Engine stopped: {app.state.fault}")
        if not all((s, "1h") in eng.F and s in eng.scores for s in SYMBOLS):
            raise HTTPException(503, "Another copy of the bot holds this account. Standing by" if eng.stage == "standby" else f"Could not start, trying again: {eng.start_error}" if eng.start_error else "Loading market history. This takes about a minute")

    def sym(symbol: str = "BTCUSDT"):
        if symbol not in SYMBOLS:
            raise HTTPException(404, "unknown symbol")
        return symbol

    A, R = [Depends(auth)], [Depends(auth), Depends(ready)]

    @app.get("/api/health")
    def health():
        return {"ok": not app.state.fault, "stage": eng.stage, "last_evaluation": eng.last_eval}

    @app.post("/api/login")
    def login(req: Request, resp: Response, body: dict = Body(...)):
        now = time.time()
        who = req.client.host if req.client else ""
        if who in ("127.0.0.1", "::1"):                      # our own proxy; it appends the real address last
            who = req.headers.get("x-forwarded-for", who).split(",")[-1].strip()
        fails[:] = [f for f in fails if f[0] > now - 300]
        if sum(f[1] == who for f in fails) >= 8 or len(fails) >= 200:      # a stranger's guesses must not lock the owner out
            raise HTTPException(429, "Too many attempts. Wait five minutes")
        p = eng.db.get("password")
        h = hashlib.scrypt(str(body.get("password", ""))[:200].encode(), salt=bytes.fromhex(p["salt"]), n=2**14, r=8, p=1)
        if not hmac.compare_digest(h.hex(), p["hash"]):
            fails.append((now, who))
            eng.db.audit("api", "login_failed")
            raise HTTPException(401, "Wrong password")
        t = secrets.token_urlsafe(32)
        ses = {k: v for k, v in (eng.db.get("sessions") or {}).items() if v > now}
        eng.db.put("sessions", {**ses, tok(t): now + TTL})
        eng.db.audit("user", "login")
        resp.set_cookie(COOKIE, t, max_age=TTL, httponly=True, samesite="strict", secure=req.url.scheme == "https" or req.headers.get("x-forwarded-proto") == "https")
        return {"ok": True}

    @app.post("/api/logout", dependencies=A)
    def logout(req: Request, resp: Response):
        s = eng.db.get("sessions") or {}
        s.pop(tok(req.cookies[COOKIE]), None)
        eng.db.put("sessions", s)
        resp.delete_cookie(COOKIE)
        return {"ok": True}

    @app.get("/api/state", dependencies=R)
    async def state():
        return {**clean(eng.snapshot()), "app": build}

    @app.get("/api/setups/all", dependencies=R)
    async def every_setup():
        return clean([{"symbol": s, **x} for s in SYMBOLS for x in setups.latest(eng, s)])

    @app.get("/api/setups", dependencies=R)
    async def setup(s: str = Depends(sym)):
        return clean(setups.latest(eng, s))

    @app.get("/api/engines", dependencies=R)
    async def engines(s: str = Depends(sym)):
        return clean(eng.engines(s))

    @app.get("/api/oracle", dependencies=R)
    async def orc(s: str = Depends(sym)):
        r = eng.F[s, "4h"].iloc[-1]
        px = float(eng.bars[s].close.iloc[-1])
        return clean({"symbol": s, "price": px, "horizons": eng.fc.get(s, []), "tested": {k: {x: v[x] for x in ("coverage_80", "coverage_90", "model_skill_pct", "model_t", "n_test", "uses_model")} for k, v in eng.oracle["horizons"].items()},
                      "calibration": eng._calibration(), "ood": eng._ood(eng.F[s, "1h"].iloc[-1]),
                      "bull": {"needs": float(r.swing_high), "target": float(max(r.hh50, r.swing_high)), "invalid": float(r.swing_low)}, "bear": {"needs": float(r.swing_low), "target": float(min(r.ll50, r.swing_low)), "invalid": float(r.swing_high)}})

    @app.get("/api/candles", dependencies=R)
    async def candles(tf: str = "1h", s: str = Depends(sym)):
        from . import features
        if tf not in ("5m", "15m", "1h", "4h"):
            raise HTTPException(400, "timeframe")
        f = (eng.F[s, tf] if tf in ("1h", "4h") else features.build(eng.bars[s].iloc[-3000 if tf == "5m" else -12000:], tf))
        g, f = f.iloc[-1000:], f.iloc[-400:]                    # long history to scroll through; structure from the recent part
        t, tg = f.index.as_unit("s").asi8.tolist(), g.index.as_unit("s").asi8.tolist()
        col = lambda k: [[a, b] for a, b in zip(tg, g[k].tolist()) if b == b]
        zones, end = [], t[-1]
        for kind, new, a, b in (("fvg", "fvg_new", ("fvg_up_bot", "fvg_up_top"), ("fvg_dn_bot", "fvg_dn_top")), ("ob", "ob_new", ("ob_up_bot", "ob_up_top"), ("ob_dn_bot", "ob_dn_top"))):
            for i in np.flatnonzero(f[new].to_numpy())[-14:]:
                sd = int(f[new].iloc[i])
                lo, hi = (float(f[c].iloc[i]) for c in (a if sd > 0 else b))
                later = f.iloc[i + 1:]
                broke = (later.close < lo) if sd > 0 else (later.close > hi)
                if not broke.any():
                    zones.append({"kind": kind, "side": sd, "from": t[i], "to": end, "lo": lo, "hi": hi})
        h, e = np.histogram(((f.high + f.low + f.close) / 3).to_numpy(), bins=48, weights=f.volume.to_numpy())
        poc = int(h.argmax())
        lo = hi = poc
        while h[lo:hi + 1].sum() < 0.7 * h.sum():
            up, dn = h[hi + 1] if hi < 47 else -1, h[lo - 1] if lo > 0 else -1
            hi, lo = (hi + 1, lo) if up >= dn else (hi, lo - 1)
        r = f.iloc[-1]
        marks = [{"book": x["book"], **{k: json.loads(x["body"]).get(k) for k in ("side", "entry", "exit_price", "stop", "tps", "opened", "closed", "status", "strategy", "net_r")}}
                 for x in eng.db.rows("SELECT book, body FROM trades WHERE symbol=? AND status IN ('OPEN','CLOSED') ORDER BY opened DESC LIMIT 30", s)]
        return clean({"symbol": s, "tf": tf, "candles": [[a, *v] for a, v in zip(tg, g[["open", "high", "low", "close", "volume"]].to_numpy().tolist())],
                      "ema50": col("ema50"), "ema200": col("ema200"), "vwap": col("vwap"), "cvd": [[a, b] for a, b in zip(tg, g.delta.fillna(0).cumsum().tolist())], "zones": zones,
                      "profile": {"edges": e.tolist(), "vol": h.tolist(), "poc": float((e[poc] + e[poc + 1]) / 2), "vah": float(e[hi + 1]), "val": float(e[lo])},
                      "breaks": [[a, int(b), int(c)] for a, b, c in zip(t, f.bos.tolist(), f.choch.tolist()) if b][-20:], "levels": {"swing_high": r.swing_high, "swing_low": r.swing_low, "high50": r.hh50, "low50": r.ll50}, "trades": marks})

    @app.get("/api/liquidity", dependencies=R)
    async def liq(s: str = Depends(sym)):
        q, r = eng.quote[s], eng.F[s, "1h"].iloc[-1]
        f = eng.F[s, "1h"].iloc[-200:]
        piv = lambda c: sorted({float(x) for x in f[c].dropna()})
        px = (q["bid"] + q["ask"]) / 2
        return clean({"symbol": s, "price": px, "bids": q["bids"] or [], "asks": q["asks"] or [], "above": [p for p in piv("swing_high") if p > px][:6], "below": [p for p in piv("swing_low") if p < px][::-1][:6],
                      "derivatives": {"funding": r.funding, "funding_z": r.funding_z, "oi_change_6h": r.oi_chg, "crowd_z": r.crowd_z, "top_z": r.top_z},
                      "open_interest": (eng.metrics[s]["sum_open_interest"].dropna().iloc[-288::6].tolist() if "sum_open_interest" in eng.metrics[s] else []), "liquidations": [x for x in eng.feed.status().get("liquidations", []) if x["symbol"] == s]})

    @app.get("/api/decisions", dependencies=A)
    def decisions(limit: int = 60, book: str = ""):
        q = "SELECT * FROM decisions" + (" WHERE book=?" if book else "") + " ORDER BY id DESC LIMIT ?"
        a = ([book] if book else []) + [min(max(limit, 1), 300)]
        return [{**r, "body": json.loads(r["body"])} for r in eng.db.rows(q, *a)]

    @app.get("/api/trades", dependencies=A)
    def trades():
        return [json.loads(r["body"]) for r in eng.db.rows("SELECT body FROM trades WHERE status='CLOSED' ORDER BY closed DESC LIMIT 300")]

    @app.get("/api/trades/{tid}/orders", dependencies=A)
    def orders(tid: str):
        o = eng.db.rows("SELECT * FROM orders WHERE trade_id=? ORDER BY ts", tid)
        for x in o:
            x["events"] = eng.db.rows("SELECT ts, old, new, note FROM order_events WHERE cid=? ORDER BY id", x["cid"])
        return o

    @app.get("/api/equity", dependencies=A)
    def equity():
        d = eng.db.rows("SELECT * FROM equity ORDER BY ts DESC LIMIT 6000")[::-1]
        return {b: [[r["ts"], r["equity"]] for r in d if r["book"] == b] for b in ("main", "challenger")}

    @app.get("/api/strategies", dependencies=A)
    def strategies():
        return clean({k: eng.reg.get(k) for k in ("families", "gates", "costs", "trials", "holdout_span", "created", "ml", "brain_ic", "data_audit")})

    @app.get("/api/incidents", dependencies=A)
    def incidents():
        return {"incidents": eng.db.rows("SELECT * FROM incidents ORDER BY id DESC LIMIT 100"), "audit": eng.db.rows("SELECT ts, actor, action, detail FROM audit ORDER BY id DESC LIMIT 60"), "audit_intact": eng.db.verify_audit()}

    @app.get("/api/sizing", dependencies=R)
    async def sizing(s: str = Depends(sym), stop_pct: float = 0.0):
        """Would the exchange accept a position that respects the risk limit, for each account size?"""
        q, r = eng.quote[s], eng.F[s, "4h"].iloc[-1]
        px = q["ask"]
        sp = stop_pct / 100 if stop_pct > 0 else 2 * float(r.atr_pct)
        if not 0.0005 <= sp <= 0.5:
            raise HTTPException(400, "stop must be between 0.05% and 50%")
        m = shield.Market(q["bid"], q["ask"], 0, min(float(r.vol_rank), 0.9), 2, True)
        rows = []
        for e in (100, 250, 500, 1000, 5000, 10000):
            v = shield.check(s, 1, px, px * (1 - sp), shield.Account(e, e, e, e), m, eng.limits, eng.filters[s], eng.costs, eng.now)
            rows.append({"equity": e, "ok": v.approved, "qty": v.qty, "notional": v.notional, "risk": v.risk_usd, "fees": v.notional * 2 * (eng.costs.taker + eng.costs.slippage), "why": "; ".join(v.reasons)})
        return clean({"symbol": s, "price": px, "stop_pct": 100 * sp, "filters": eng.filters[s].__dict__, "rows": rows})

    @app.get("/api/leverage", dependencies=R)
    async def leverage(s: str = Depends(sym), equity: float = 1000, lev: float = 3, days: int = 30):
        """What random entries with this leverage would do, resampled from the market's own daily moves."""
        if not (10 <= equity <= 1e7 and 1 <= lev <= 125 and 1 <= days <= 365):
            raise HTTPException(400, "out of range")
        b = eng.bars[s]
        d = b.resample("1D").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).iloc[1:-1]
        rng = np.random.default_rng(5)
        ix, side = rng.integers(0, len(d), (4000, days)), rng.choice([-1, 1], (4000, days))
        c, h, l = (d[k].to_numpy() / d.open.to_numpy() - 1 for k in ("close", "high", "low"))
        worst = np.where(side > 0, l[ix], -h[ix])
        dead = (worst * lev <= -(1 - lev * eng.limits.maintenance_margin)).cumsum(1) > 0
        fee = 2 * (eng.costs.taker + eng.costs.slippage) * lev
        eq = np.cumprod(np.maximum(0, 1 + side * c[ix] * lev - fee), 1)
        eq = np.where(dead, 0, eq)[:, -1] * equity
        return clean({"days_sampled": len(d), "wipeout": float(dead[:, -1].mean()), "p10": np.quantile(eq, .1), "median": np.median(eq), "p90": np.quantile(eq, .9), "loss_chance": float((eq < equity).mean()),
                      "fees_pct_per_month": 100 * fee * 30, "liquidation_move_pct": 100 * (1 / lev - eng.limits.maintenance_margin), "allowed": lev <= eng.limits.max_leverage})

    async def act(fn, *a):
        try:
            fn(*a)
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except (ValueError, TypeError) as e:
            raise HTTPException(400, str(e))
        return clean(eng.snapshot())

    @app.post("/api/control", dependencies=R)
    async def control(body: dict = Body(...)):
        return await act(eng.control, str(body.get("action")))

    @app.post("/api/mode", dependencies=R)
    async def mode(body: dict = Body(...)):
        return await act(eng.set_mode, str(body.get("mode")))

    @app.post("/api/limits", dependencies=R)
    async def limits(body: dict = Body(...)):
        return await act(eng.set_limits, body)

    signals_api.add(app, desk, desk_why, A, clean)

    if web and web.exists():
        rootp = web.resolve()

        @app.get("/{path:path}")
        def static(path: str):
            for c in (path, path + ".html", path + "/index.html", "index.html"):
                p = (rootp / c).resolve()
                if p.is_file() and p.is_relative_to(rootp):
                    return FileResponse(p, headers={"Cache-Control": "public, max-age=31536000, immutable" if "/_next/static/" in str(p) else "no-cache"})
            raise HTTPException(404)
    return app
