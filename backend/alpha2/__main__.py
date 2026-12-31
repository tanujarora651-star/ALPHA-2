"""Run ALPHA 2:  python -m alpha2 [--replay 2026-11-01] [--port 8420]"""
import argparse, json, os, secrets
from pathlib import Path
import uvicorn
from .api import make_app, set_password
from .db import DB
from .engine import Engine
from .feeds import BinanceFeed, ReplayFeed
from .signals.desk import Desk, agreement
from .signals.feed import MinuteFeed

HERE = Path(__file__).resolve().parents[2]
p = argparse.ArgumentParser(prog="alpha2")
p.add_argument("--data", default=os.environ.get("ALPHA2_DATA", str(HERE / "data")), help="state and history folder")
p.add_argument("--replay", help="start date: play recorded data instead of the live feed")
p.add_argument("--end", help="replay end date")
p.add_argument("--delay", type=float, default=1.0, help="replay seconds per 5m bar")
p.add_argument("--venue", default="auto", choices=["auto", "futures", "spot"])
p.add_argument("--cash", type=float, default=10_000, help="paper balance for a new account")
p.add_argument("--no-signals", action="store_true", help="run without the scalp and intraday signals desk")
p.add_argument("--reset-password", action="store_true", help="make a new app password, show it once and sign everyone out")
p.add_argument("--new-password", action="store_true", help="like --reset-password, but only prints the password; works while the bot runs")
p.add_argument("--host", default="127.0.0.1")
p.add_argument("--port", type=int, default=8420)
a = p.parse_args()
data = Path(a.data)
if a.new_password:
    (data / "live").mkdir(parents=True, exist_ok=True)
    db, pw = DB(str(data / "live" / "alpha2.db")), secrets.token_urlsafe(9)
    set_password(db, pw)
    db.put("sessions", {})
    db.audit("operator", "new_password")
    print(pw)
    raise SystemExit
feed = ReplayFeed(data / "parquet", a.replay, a.end, a.delay) if a.replay else BinanceFeed(data / "parquet", a.venue)
load = lambda n: json.loads((HERE / "research" / n).read_text())
# replay and live never share an account
eng = Engine(data / ("replay" if a.replay else "live"), load("registry.json"), load("oracle.json"), feed, a.cash, load("events.json")["events"])
if a.reset_password:
    eng.db.x("DELETE FROM kv WHERE k IN ('password', 'sessions')")
desk, why = None, "The signals desk needs live 1-minute data. This replay holds only 5-minute candles" if a.replay else "The signals desk is switched off"
if not a.replay and not a.no_signals:
    desk = Desk(data / "live", load("signals.json"), MinuteFeed(venue=a.venue))
    desk.peer = agreement(eng, desk)
uvicorn.run(make_app(eng, HERE / "frontend" / "out", os.environ.get("ALPHA2_PASSWORD"), desk, why), host=a.host, port=a.port, log_level="warning", workers=1)
