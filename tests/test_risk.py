import math, random
import pytest
from alpha2 import adversary, shield
from alpha2.config import Costs, RiskLimits

L, C = RiskLimits(), Costs()
F = shield.Filters(0.1, 0.001, 100, "test")
M = lambda **k: shield.Market(**{**dict(bid=49999, ask=50001, age_s=1, vol_rank=0.5, est_slippage_bps=2), **k})
A = lambda e=10000, **k: shield.Account(**{**dict(equity=e, day_start=e, week_start=e, peak=e), **k})
go = lambda a=None, m=None, side=1, entry=50000, stop=49000, lim=L: shield.check("BTCUSDT", side, entry, stop, a or A(), m or M(), lim, F, C, 1000)


def test_size_respects_risk_including_costs():
    v = go()
    assert v.approved
    loss = v.qty * 1000 + v.qty * (50000 + 49000) * (C.taker + C.slippage)
    assert loss <= 10000 * L.risk_per_trade + 1e-6 and loss > 0.9 * 25


def test_too_small_to_split_is_rejected():
    f = shield.Filters(0.01, 1, 5, "test")
    ck = lambda e: shield.check("SOLUSDT", 1, 60, 56, A(e), M(bid=59.99, ask=60.01), L, f, C, 0)
    assert any("cannot be split" in x for x in ck(4000).reasons)
    assert ck(10000).approved


def test_property_never_exceeds_limits():
    r = random.Random(4)
    for _ in range(5000):
        e, px, side = r.uniform(50, 1e6), r.uniform(1, 1e5), r.choice([1, -1])
        stop = px * (1 - side * r.uniform(0.0005, 0.2))
        pos = [{"symbol": f"X{i}", "side": r.choice([1, -1]), "notional": r.uniform(0, 2) * e, "risk": r.uniform(0, 0.005) * e} for i in range(r.randint(0, 3))]
        v = shield.check("BTCUSDT", side, px, stop, A(e, positions=pos), M(bid=px * .9999, ask=px * 1.0001, vol_rank=r.random()), L, F, C, 0)
        if v.approved:
            assert v.risk_usd <= e * L.risk_per_trade * 1.0001
            assert v.notional + sum(p["notional"] for p in pos) <= e * L.max_leverage * 1.0001
            assert v.risk_usd + sum(p["risk"] for p in pos) <= e * L.max_total_risk * 1.0001
            assert v.notional >= F.min_notional and abs(v.qty / F.step - round(v.qty / F.step)) < 1e-6


@pytest.mark.parametrize("equity,ok", [(100, False), (250, False), (500, False), (1000, True), (10000, True)])
def test_small_accounts(equity, ok):
    v = go(A(equity), stop=49900 if equity == 1000 else 49000)
    assert v.approved is ok
    if not ok:
        assert any("below the exchange minimum" in x for x in v.reasons)


@pytest.mark.parametrize("acc,word", [
    (dict(day_start=10160), "Daily"), (dict(week_start=10320), "Weekly"), (dict(peak=10530), "Drawdown"), (dict(killed=True), "Emergency"),
    (dict(cooldown_until=5000), "Cooling"), (dict(entries_last_hour=4), "rate"), (dict(entries_blocked="Waiting for reconciliation"), "reconciliation"),
    (dict(positions=[{"symbol": "BTCUSDT", "side": 1, "notional": 1, "risk": 0}]), "averaging"),
    (dict(positions=[{"symbol": x, "side": 1, "notional": 1, "risk": 0} for x in "ab"]), "same direction")])
def test_account_blocks(acc, word):
    v = go(A(**acc))
    assert not v.approved and any(word in x for x in v.reasons)


@pytest.mark.parametrize("mk", [dict(age_s=60), dict(ask=50100), dict(est_slippage_bps=30), dict(vol_rank=0.99), dict(vol_rank=math.nan), dict(healthy=False), dict(bid=50010, ask=50000)])
def test_market_blocks(mk):
    assert not go(m=M(**mk)).approved


@pytest.mark.parametrize("kw", [dict(stop=51000), dict(stop=50000), dict(entry=math.nan), dict(stop=-1), dict(side=0), dict(entry=math.inf)])
def test_nonsense_rejected(kw):
    assert not go(**kw).approved


def test_limits_can_only_tighten():
    assert shield.tighten(L, {"risk_per_trade": 0.001}).risk_per_trade == 0.001
    for bad in ({"daily_loss": 0.02}, {"max_leverage": 20}, {"risk_per_trade": 0}, {"max_data_age_s": 9999}, {"risk_per_trade": math.nan}):
        with pytest.raises(ValueError):
            shield.tighten(L, bad)


class Row(dict):
    __getattr__ = dict.get


ROW = Row(atr=500, delta_z=0, crowd_z=0, funding=0.0001, hh50=60000, ll50=40000)
EV = dict(mean_r=0.2, lower_r=0.05, upper_r=0.3, cost_r=0.07)
PLAN = dict(side=1, entry=50000, stop=49000, signal_price=50000, ev=EV, status="VALIDATED", regime_stats=None, style="trend")
CTX = dict(book="main", regime="range", htf="4h", event="", ood=[], same_side=0)
rv = lambda p={}, c={}, r={}: adversary.review({**PLAN, **p}, Row({**ROW, **r}), None, {**CTX, **c})["verdict"]


def test_adversary():
    assert rv() == "APPROVE"
    assert rv(dict(status="EXPERIMENTAL")) == "REJECT"
    assert rv(dict(ev={**EV, "lower_r": -0.01})) == "REJECT"
    assert rv(dict(ev={**EV, "lower_r": -0.01}, status="EXPERIMENTAL"), dict(book="challenger")) == "APPROVE"
    assert rv(dict(ev={**EV, "mean_r": -0.01}), dict(book="challenger")) == "REJECT"
    assert rv(dict(signal_price=49400)) == "REJECT"
    assert rv(c=dict(event="FOMC decision")) == "REJECT"
    assert rv(c=dict(ood=["delta_z"])) == "REJECT"
    assert rv(r=dict(delta_z=-2, crowd_z=3, funding=0.001)) == "WAIT"
