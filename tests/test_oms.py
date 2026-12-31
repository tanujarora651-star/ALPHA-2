from dataclasses import asdict
import numpy as np, pandas as pd, pytest
from alpha2 import simulate
from alpha2.config import Costs, TREND, REVERT
from alpha2.db import DB, LeaseHeld
from alpha2.exchange import PaperExchange
from alpha2.oms import OMS, IllegalTransition, client_id
from alpha2.shield import ASSUMED, Verdict
from conftest import synth

T0 = 1_767_225_600_000


def rig(d, name="main"):
    db = DB(str(d / "a.db"))
    ex = PaperExchange(str(d / "x.db"), 10000, ASSUMED)
    o = OMS(name, db, ex)
    o.now = T0
    ex.on_quote("BTCUSDT", 49999, 50001, T0)
    return db, ex, o


PLAN = dict(strategy="t", symbol="BTCUSDT", side=1, signal_ts=T0, entry=50001, stop=49001, atr=500, exit=asdict(TREND), expires=T0 + 10**9)
OK = Verdict(True, [], qty=0.02, notional=1000, risk_usd=25)


def live(tmp_path, **k):
    db, ex, o = rig(tmp_path)
    assert o.reconcile() == []
    return db, ex, o, o.open_trade({**PLAN, **k}, OK)


def test_open_places_verified_protection(tmp_path):
    db, ex, o, t = live(tmp_path)
    kinds = sorted(x["type"] for x in ex.open_orders())
    assert kinds == ["STOP_MARKET"] + ["TAKE_PROFIT"] * 3 and all(x["reduce_only"] for x in ex.open_orders())
    assert sum(x["qty"] for x in ex.open_orders() if x["type"] == "TAKE_PROFIT") == pytest.approx(0.02)


def test_no_entry_before_reconcile_or_without_approval(tmp_path):
    _, ex, o = rig(tmp_path)
    assert o.open_trade(PLAN, OK) is None and not ex.positions()
    o.reconcile()
    with pytest.raises(PermissionError):
        o.open_trade(PLAN, Verdict(False, ["no"], qty=1))


def test_same_signal_never_trades_twice(tmp_path):
    db, ex, o, t = live(tmp_path)
    assert o.open_trade(PLAN, OK) is None
    assert ex.position("BTCUSDT")["qty"] == 0.02


@pytest.mark.parametrize("fault", ["timeout_after_accept", "timeout_before_accept"])
def test_lost_reply_does_not_double_the_order(tmp_path, fault):
    db, ex, o = rig(tmp_path)
    o.reconcile()
    ex.faults = [fault]
    t = o.open_trade(PLAN, OK)
    assert t and ex.position("BTCUSDT")["qty"] == 0.02
    assert ex.c.execute("SELECT count(*) FROM o WHERE type='MARKET'").fetchone()[0] == 1
    assert any(e["new"] == "UNKNOWN" for e in db.rows("SELECT * FROM order_events"))


def test_unresolvable_order_blocks_entries(tmp_path):
    db, ex, o = rig(tmp_path)
    o.reconcile()
    ex.faults = ["timeout_after_accept"] + ["timeout_query"] * 3
    assert o.open_trade(PLAN, OK) is None and "unknown state" in o.blocked
    assert ex.position("BTCUSDT")                      # it did fill, and nobody guessed
    o2 = OMS("main", db, ex)
    o2.now = T0 + 1
    o2.reconcile()
    assert ex.position("BTCUSDT") is None              # unprotected orphan is flattened on reconcile


def test_failed_stop_flattens_and_blocks(tmp_path):
    db, ex, o = rig(tmp_path)
    o.reconcile()
    ex.faults = ["reject_stop"]
    assert o.open_trade(PLAN, OK) is None
    assert ex.position("BTCUSDT") is None and not ex.open_orders() and o.blocked
    assert o.open_trade({**PLAN, "signal_ts": T0 + 5}, OK) is None


def test_partial_fill_protects_actual_size(tmp_path):
    db, ex, o = rig(tmp_path)
    o.reconcile()
    ex.faults = ["partial_fill"]
    t = o.open_trade(PLAN, OK)
    assert t["qty"] == 0.01 == ex.position("BTCUSDT")["qty"]
    assert [x["qty"] for x in ex.open_orders() if x["type"] == "STOP_MARKET"] == [0.01]


def test_restart_reconciles(tmp_path):
    db, ex, o, t = live(tmp_path)
    for x in ex.open_orders():                         # protection vanishes while the bot is down
        ex.cancel(x["cid"])
    db.c.close(); ex.c.close()
    db, ex, o = rig(tmp_path)
    assert "reconcil" in o.blocked.lower()
    issues = o.reconcile()
    assert any("no protective stop" in i for i in issues) and not o.blocked
    assert any(x["type"] == "STOP_MARKET" and x["status"] == "NEW" for x in ex.open_orders())


def test_stop_filled_while_down(tmp_path):
    db, ex, o, t = live(tmp_path)
    ex.on_range("BTCUSDT", 50000, 50000, 48000, T0 + 9)
    o2 = OMS("main", db, ex)
    o2.now = T0 + 10
    o2.reconcile()
    c = db.rows("SELECT * FROM trades")[0]
    assert c["status"] == "CLOSED" and not o2.open_trades() and not ex.open_orders()


def test_orphan_position_is_closed(tmp_path):
    db, ex, o = rig(tmp_path)
    ex.place("manual", "BTCUSDT", -1, "MARKET", 0.01)
    assert any("no trade record" in i for i in o.reconcile()) and not ex.positions()


def test_exchange_validation(tmp_path):
    _, ex, _ = rig(tmp_path)
    for a in [("a", "BTCUSDT", 1, "MARKET", 0.0205), ("b", "BTCUSDT", 1, "MARKET", 0.001), ("c", "BTCUSDT", 1, "MARKET", 5.0), ("e", "BTCUSDT", -1, "STOP_MARKET", 0.01, 49000, True)]:
        with pytest.raises(Exception):
            ex.place(*a)
    assert not ex.positions()


def test_book_walk_and_depth_limit(tmp_path):
    _, ex, _ = rig(tmp_path)
    ex.on_quote("BTCUSDT", 49999, 50000, T0, [(49999, 1)], [(50000, 0.01), (50100, 0.01)])
    x = ex.place("d", "BTCUSDT", 1, "MARKET", 0.03)
    assert x["filled"] == 0.02 and x["avg"] == pytest.approx(50050) and x["status"] == "EXPIRED"


def test_illegal_transition(tmp_path):
    db, ex, o, t = live(tmp_path)
    with pytest.raises(IllegalTransition):
        o._state(client_id("main", t["id"], "entry", 0), "SUBMITTED")


def test_single_executor_and_audit(tmp_path):
    a, b = DB(str(tmp_path / "z.db")), DB(str(tmp_path / "z.db"))
    a.take_lease()
    a.take_lease()
    with pytest.raises(LeaseHeld):
        b.take_lease()
    a.drop_lease()
    b.take_lease()
    a.audit("x", "1"); a.audit("x", "2")
    assert a.verify_audit()
    a.x("UPDATE audit SET detail='edited' WHERE id=1")
    assert not a.verify_audit()


@pytest.mark.parametrize("ex_rule", [TREND, REVERT])
@pytest.mark.parametrize("side", [1, -1])
def test_paper_matches_backtest(tmp_path, ex_rule, side):
    """The same signals through the order manager and through the backtest must give the same result."""
    diffs = []
    for sd in range(8):
        d = tmp_path / str(sd)
        d.mkdir()
        db, ex, o = rig(d)
        ex.filters = {"BTCUSDT": type(ASSUMED["BTCUSDT"])(0.0001, 0.000001, 1)}
        o.reconcile()
        b = synth(1400, seed=sd + 9)
        f = pd.DataFrame({"close_ts": [b.index[20]], "atr": [120.0]}, index=[b.index[8]])
        want = simulate.run(simulate.Bars(b, None), f, pd.Series([side], index=f.index), ex_rule, "1h", Costs()).iloc[0]
        ms = lambda t: int(t.timestamp() * 1000)
        t0, px = ms(b.index[20]), b.open.iloc[20]
        o.now = t0
        ex.on_quote("BTCUSDT", px, px, t0)
        risk = ex_rule.stop_atr * 120
        t = o.open_trade(dict(PLAN, side=side, signal_ts=t0, entry=px, stop=px - side * risk, atr=120.0, exit=asdict(ex_rule), expires=t0 + ex_rule.max_bars * 3_600_000), Verdict(True, [], qty=0.09))
        for ts, r in b.iloc[20:].iterrows():
            o.now = ms(ts) + 300_000
            ex.on_range("BTCUSDT", r.open, r.high, r.low, o.now)
            if o.sync(t):
                break
            ex.on_quote("BTCUSDT", r.close, r.close, o.now)
            o.manage(t, r.high, r.low)
            if t["status"] == "CLOSED":
                break
        assert t["status"] == "CLOSED" and (t["closed"] == ms(want.exit_ts))
        diffs.append(abs(t["net_r"] - want.net_r))
    assert max(diffs) < 0.02, diffs
