import hashlib, io, zipfile
import httpx, numpy as np, pandas as pd, pytest
from alpha2 import archive, brains, features, integrity, regime, simulate, stats
from alpha2.config import Costs, Exit, TREND, REVERT
from alpha2.position import Position
from alpha2.strategies import FAMILIES
from conftest import synth


def _frames(b):
    fu = pd.DataFrame({"last_funding_rate": np.random.default_rng(3).normal(1e-4, 1e-4, len(b) // 96)}, index=b.index[::96][:len(b) // 96])
    m = pd.DataFrame({"sum_open_interest": 1e5 + np.arange(len(b)) % 977, "count_long_short_ratio": 1.5 + np.sin(np.arange(len(b)) / 300) / 5,
                      "sum_toptrader_long_short_ratio": 1.2 + np.cos(np.arange(len(b)) / 200) / 5}, index=b.index)
    return fu, m


@pytest.mark.parametrize("tf", ["15m", "1h", "4h"])
def test_no_lookahead(bars, tf):
    """Cutting off the future must not change any past feature, regime, score or signal."""
    fu, m = _frames(bars)
    cut = bars.index[30000]
    full = features.build(bars, tf, fu, m)
    part = features.build(bars[bars.index < cut], tf, fu[fu.index < cut], m[m.index < cut])
    a = full.loc[part.index]
    pd.testing.assert_frame_equal(a, part, check_freq=False)
    pd.testing.assert_series_equal(regime.classify(full).loc[part.index], regime.classify(part), check_freq=False)
    pd.testing.assert_frame_equal(brains.scores(full).loc[part.index], brains.scores(part), check_freq=False)
    for fam in FAMILIES:
        if tf in fam.tfs:
            for p in fam.params:
                x, y = fam.fn(full, p).loc[part.index], fam.fn(part, p)
                assert (x.to_numpy() == y.to_numpy()).all(), fam.name


def test_resample_drops_incomplete():
    b = synth(1000)
    b = b.drop(b.index[15])
    assert b.index[0] + pd.Timedelta("1h") not in features.resample(b, "1h").index


def test_stop_before_target_and_gap():
    p = Position(1, 100, 1, 0.5, TREND)
    assert p.step(100, 110, 98.5) == [("stop", 99.0, 1.0)]
    p = Position(1, 100, 1, 0.5, TREND)
    assert p.step(97, 97.5, 96)[0][1] == 97          # gapped open, worse than the stop
    p = Position(-1, 100, 1, 0.5, TREND)
    assert p.step(103, 104, 102)[0][1] == 103


def test_stop_never_loosens():
    r = np.random.default_rng(0)
    for s in (1, -1):
        for ex in (TREND, REVERT):
            for _ in range(200):
                p, px = Position(s, 100.0, 1.0, 0.5, ex), 100.0
                for _ in range(80):
                    o = px
                    px += r.normal(0, 0.4)
                    p.step(o, max(o, px) + 0.1, min(o, px) - 0.1)
                    if p.remaining <= 1e-9:
                        break
                    n = p.desired_stop()
                    assert (n - p.stop) * s >= 0
                    p.stop = n


def test_backtest_arithmetic():
    ix = pd.date_range("2026-01-01", periods=30, freq="5min", tz="UTC")
    b = pd.DataFrame({"open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0}, index=ix)
    b.iloc[20:, :] = [95, 95.5, 94.5, 95]
    f = pd.DataFrame({"close_ts": [ix[12]], "atr": [1.0]}, index=[ix[0]])
    fu = pd.DataFrame({"last_funding_rate": [0.001]}, index=[ix[14]])
    t = simulate.run(simulate.Bars(b, fu), f, pd.Series([1], index=f.index), Exit(2.0, (1.5, 3, 5)), "1h", Costs(0.0005, 0.0002)).iloc[0]
    assert t.reason == "stop" and t.entry == 100
    assert t.gross_r == pytest.approx(-2.5)          # filled at the 95 open, not at the 98 stop
    assert t.cost_r == pytest.approx(((100 + 95) * 0.0007 + 100 * 0.001) / 2)


def test_random_entries_have_no_gross_edge():
    """The simulator itself must not create profit."""
    out = []
    for sd in range(6):
        b = synth(40000, seed=sd + 50)
        f = features.build(b, "1h")
        fam = next(x for x in FAMILIES if x.name == "random_entry")
        out += [simulate.run(simulate.Bars(b, None), f, fam.fn(f, p), TREND, "1h", Costs()) for p in (1, 2)]
    d = pd.concat(out)
    assert len(d) > 300 and abs(d.gross_r.mean()) < 3 * d.gross_r.std() / np.sqrt(len(d))


def test_integrity():
    b = synth(500)
    a = integrity.audit_bars(b.drop(b.index[100:103]))
    assert a["missing_bars"] == 3 and a["gaps"] == 1
    good = b.iloc[1].to_dict()
    assert integrity.check_live_bar(b.iloc[0], b.index[1], good) == []
    assert integrity.check_live_bar(b.iloc[0], b.index[2], good)
    assert integrity.check_live_bar(b.iloc[0], b.index[1], {**good, "high": good["low"] * 0.9})
    assert integrity.check_live_bar(b.iloc[0], b.index[1], {**good, "close": float("nan")})
    assert integrity.check_live_bar(b.iloc[0], b.index[1], {**good, "taker_buy_volume": good["volume"] * 2})


def test_archive_checksum(tmp_path):
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("a.csv", "1,2\n")
    ok = hashlib.sha256(z.getvalue()).hexdigest()
    mk = lambda h: httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=f"{h}  a.zip") if str(r.url).endswith("CHECKSUM") else httpx.Response(200, content=z.getvalue())))
    assert archive.fetch_zip(mk(ok), "good.zip", tmp_path) == z.getvalue()
    with pytest.raises(archive.ChecksumError):
        archive.fetch_zip(mk("0" * 64), "bad.zip", tmp_path)
    assert not (tmp_path / "bad.zip").exists()


def test_deflated_sharpe_penalises_trials():
    r = np.random.default_rng(1)
    d = pd.Series(r.normal(0.06, 1, 1500))
    few, many = r.normal(0, 0.03, 2), r.normal(0, 0.03, 500)
    assert stats.deflated_sharpe(d, few) > stats.deflated_sharpe(d, many)
