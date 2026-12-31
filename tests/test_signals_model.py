"""Signal maths: no look-ahead, price ordering, cost arithmetic and the fill rules."""
import numpy as np, pandas as pd, pytest
from alpha2.config import Costs
from alpha2.signals import model as M
from conftest import synth

PAIRS = [(m, tf) for m in M.TFS for tf in M.TFS[m]]


def m1(n=30000, seed=1):
    b = synth(n, seed=seed)
    b.index = pd.date_range("2025-03-01", periods=n, freq="1min", tz="UTC", name="ts")
    return b


@pytest.fixture(scope="module")
def data():
    return m1()


@pytest.mark.parametrize("tf", ["1m", "3m", "5m", "15m"])
def test_no_lookahead(data, tf):
    """Cut the future off, or replace it with nonsense: every earlier value and signal must stay the same."""
    full = M.build(data, tf)
    for cut in (21007, 24999, 28333):
        wild = data.copy()
        wild.iloc[cut:] *= 3.7
        for d in (data.iloc[:cut], wild):
            f = M.build(d, tf)
            done = data.index[cut - 1] + pd.Timedelta("1min")
            a, b = full[full.close_ts <= done], f[f.close_ts <= done]
            pd.testing.assert_frame_equal(a, b)
            for fam, (ps, _) in {**M.FAMILIES, **M.BASELINES}.items():
                for p in ps:
                    pd.testing.assert_frame_equal(M.signals(full, fam, p).loc[a.index], M.signals(f, fam, p).loc[b.index])


def test_every_family_fires_both_ways():
    f = M.build(m1(60000, 4), "1m")
    for fam, (ps, _) in {**M.FAMILIES, **M.BASELINES}.items():
        p = 1.2 if fam == "flow_imbalance" else ps[0]              # synthetic order flow is too even to reach the real threshold
        assert {-1, 1} <= set(M.signals(f, fam, p).side), fam


def test_candles_need_every_minute(data):
    d = data.drop(data.index[31])
    for tf in ("3m", "5m", "15m"):
        n = M.MIN[tf]
        f = M.resample(d, tf)
        assert data.index[31].floor(f"{n}min") not in f.index and data.index[31].floor(f"{n}min") + pd.Timedelta(minutes=n) in f.index
    k = M.resample(data, "5m").iloc[7]
    w = data.iloc[35:40]
    assert (k.open, k.high, k.low, k.close) == (w.open.iloc[0], w.high.max(), w.low.min(), w.close.iloc[-1]) and k.volume == pytest.approx(w.volume.sum())


def test_session_vwap_restarts_at_midnight(data):
    f = M.build(data, "1m")
    i = 1440 * 3
    w = data.iloc[i:i + 10]
    assert f.svwap.iloc[i] == pytest.approx(w.quote_volume.iloc[0] / w.volume.iloc[0])
    assert f.svwap.iloc[i + 9] == pytest.approx(w.quote_volume.sum() / w.volume.sum())


@pytest.mark.parametrize("mode,tf", PAIRS)
@pytest.mark.parametrize("side", [1, -1])
def test_price_order(mode, tf, side):
    r = np.random.default_rng(3)
    for _ in range(300):
        ref, atr = 10 ** r.uniform(0, 5), 0
        atr = ref * r.uniform(1e-4, 0.02)
        p = M.plan(ref, side, ref - side * r.uniform(-1, 5) * atr, atr, mode, tf)
        chain = [p["stop"], p["zone"][0 if side > 0 else 1], p["zone"][1 if side > 0 else 0], *p["tps"]]
        assert all((b - a) * side > 0 for a, b in zip(chain, chain[1:]))
        assert atr * 0.999 <= p["risk"] <= 3.001 * atr and p["zone"][0] <= ref <= p["zone"][1]


def test_cost_arithmetic():
    # 0.05% fee and 0.02% slippage on both sides is 0.14%, plus 0.01% funding per 8 hours held
    assert M.cost_r(50000, 250, 480) == pytest.approx((0.0014 + 0.0001) * 50000 / 250)
    assert M.net_rr(2, 0.35) == pytest.approx(1.65 / 1.35)
    p = M.plan(50000.0, 1, 49990.0, 10.0, "SCALP", "1m")          # a 10 dollar stop: costs are seven times the risk
    assert p["cost_r"] > 6 and not p["eligible"] and p["net_rr"][1] < 0
    assert M.plan(50000.0, 1, 49600.0, 300.0, "SCALP", "5m")["eligible"]
    r = {"entry": 100.0, "exit_notional": 101.0, "risk": 1.0, "gross_r": 1.0}
    assert M.settle(r, 1, Costs(), 0.0001)["net_r"] == pytest.approx(1 - 201 * 0.0007 - 0.01)
    assert M.settle(r, -1, Costs(), 0.0001)["net_r"] == pytest.approx(1 - 201 * 0.0007 + 0.01)


P = {"side": 1, "zone": [99.7, 100.15], "stop": 99.0, "tps": [101.0, 102.0, 103.0], "expiry_min": 2, "hold_min": 5}
S = {"side": -1, "zone": [99.85, 100.3], "stop": 101.0, "tps": [99.0, 98.0, 97.0], "expiry_min": 2, "hold_min": 5}


def go(p, bars, **k):
    return M.play(*[list(x) for x in zip(*bars)], 0, len(bars), p, **k)


def test_fill_rules():
    flat = (100, 100.1, 99.9, 100)
    assert go(P, [(101, 101, 101, 101)] * 3)["status"] == "MISSED"
    assert go(P, [(101, 101, 101, 101)])["status"] == "WAITING"
    assert go(P, [flat] * 3)["status"] == "OPEN"
    r = go(P, [flat, (100, 103.5, 98.5, 100)])                       # both inside one minute: the stop counts
    assert r["reason"] == "stop" and r["gross_r"] == -1
    r = go(P, [flat, (97, 98, 96, 97)])                              # gap through the stop fills at the open, worse than -1R
    assert r["gross_r"] == -3
    assert go(P, [flat, (100, 101.0, 99.9, 100.5), flat])["hit"] == 0        # a touch is not a fill
    r = go(P, [flat, (100, 101.5, 99.9, 101.2), (101, 101.2, 99.5, 100)])    # target 1, then back to the entry
    assert r["reason"] == "breakeven" and r["gross_r"] == pytest.approx(1 / 3)
    assert go(P, [flat, (100, 103.5, 99.9, 103)])["gross_r"] == pytest.approx(2)
    r = go(P, [flat] * 4 + [(100, 100.6, 99.9, 100.5)] * 3)
    assert r["reason"] == "time" and r["gross_r"] == pytest.approx(.5) and r["exit_i"] == 4
    assert go(P, [flat, (100.1, 100.2, 99.9, 100)], delay=1)["entry"] == 100.1


def test_long_and_short_mirror():
    r = np.random.default_rng(5)
    for _ in range(300):
        x = 100 + np.cumsum(r.normal(0, .5, 12))
        bars = [(a, max(a, b) + abs(r.normal(0, .2)), min(a, b) - abs(r.normal(0, .2)), b) for a, b in zip(np.r_[100, x[:-1]], x)]
        flip = [(200 - o, 200 - l, 200 - h, 200 - c) for o, h, l, c in bars]
        a, b = go(P, bars), go(S, flip)
        assert a["status"] == b["status"] and a.get("reason") == b.get("reason") and a.get("gross_r", 0) == pytest.approx(b.get("gross_r", 0))


def test_config_names_round_trip():
    for u in M.units():
        assert M.parse(M.cfg(*u)) == u
