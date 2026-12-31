"""Setups on the chart must agree with the backtest, and the live candle with its parts."""
import types
import pandas as pd, pytest
from alpha2 import features, setups, simulate
from alpha2.config import Costs, TF_MIN
from alpha2.engine import Engine
from alpha2.strategies import BY_NAME
from conftest import synth

USED = (("kalman_trend", 0.02), ("trend_pullback", 15), ("ts_momentum", 90))


def fake(b, name, p, tf="4h"):
    db = types.SimpleNamespace(rows=lambda *a: [])
    return types.SimpleNamespace(bars={"X": b}, F={("X", tf): features.build(b, tf)}, db=db, pending={}, costs=Costs(), tradable=[{"name": name, "param": p, "tf": tf, "status": "EXPERIMENTAL"}])


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("name,p", USED)
def test_matches_backtest(seed, name, p):
    b = synth(30000, seed=seed + 50).iloc[:30000 - 37 * seed]
    e = fake(b, name, p)
    x = setups.latest(e, "X")[0]
    f, fam = e.F["X", "4h"], BY_NAME[name]
    f = f[f.close_ts <= b.index[-1] + pd.Timedelta("5min")]
    sig = fam.fn(f, p)
    last = sig[sig != 0].index[-1]
    d = simulate.run(simulate.Bars(b, None), f, sig.where(sig.index == last, 0), fam.exit, "4h", Costs())
    if not len(d):                                          # signal on the very last bar
        assert x["state"] == "running"
        return
    r = d.iloc[0]
    assert x["side"] == r.side and x["entry"] == pytest.approx(r.entry) and (x["first_stop"] < x["entry"]) == (r.side > 0)
    if r.reason == "open_at_end":
        assert x["state"] == "running" and "Not traded" in x["note"]
    else:
        assert x["state"] == "closed" and x["net_r"] == pytest.approx(r.net_r) and x["why"] == r.reason


def test_checks_agree_with_the_signal():
    f = features.build(synth(60000, seed=9), "4h")
    sig, seen = BY_NAME["trend_pullback"].fn(f, 15), {True: 0, False: 0}
    for i in range(260, len(f)):
        ok = all(c["ok"] for c in setups.checks("trend_pullback", f.iloc[:i + 1], 15))
        assert ok == bool(sig.iloc[i])
        seen[ok] += 1
    assert min(seen.values()) > 5


def test_live_candle():
    b = synth(600, seed=3)                                  # ends 02:00 on a day: 24 bars into the 4h candle
    e = types.SimpleNamespace(bars={"X": b}, forming={"X": (b.index[-1] + pd.Timedelta("5min"), (1.0, 9e9, 0.5, 7.0, 2.0))})
    k = Engine.live_candles(e, "X")
    n = len(b) % 48
    w = b.iloc[-n:]
    assert k["4h"] == [int(w.index[0].timestamp()), w.open.iloc[0], 9e9, 0.5, 7.0, pytest.approx(w.volume.sum() + 2)]
    assert k["5m"] == [int(e.forming["X"][0].timestamp()), 1.0, 9e9, 0.5, 7.0, 2.0] and set(k) == set(TF_MIN)
    e.forming["X"] = (b.index[-1], e.forming["X"][1])       # already closed: nothing is forming
    assert Engine.live_candles(e, "X") == {}
