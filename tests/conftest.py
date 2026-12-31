import json, sys
from pathlib import Path
import numpy as np, pandas as pd, pytest
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def synth(n=40000, seed=1, start="2026-01-01", px=50000.0):
    """Synthetic bars for unit tests only. Never used by research or the app."""
    r = np.random.default_rng(seed)
    ret = r.standard_t(4, n) * 0.0009
    c = px * np.exp(np.cumsum(ret))
    o = np.r_[px, c[:-1]]
    w = np.abs(r.normal(0, 0.0006, (2, n)))
    h, l = np.maximum(o, c) * (1 + w[0]), np.minimum(o, c) * (1 - w[1])
    v = r.lognormal(5, 0.6, n)
    return pd.DataFrame({"open": o, "high": h, "low": l, "close": c, "volume": v, "quote_volume": v * c, "taker_buy_volume": v * r.uniform(0.3, 0.7, n)},
                        index=pd.date_range(start, periods=n, freq="5min", tz="UTC", name="ts"))


@pytest.fixture(scope="session")
def bars():
    return synth()


@pytest.fixture(scope="session")
def registry():
    return json.loads((ROOT / "research/registry.json").read_text())


@pytest.fixture(scope="session")
def oracle_model():
    return json.loads((ROOT / "research/oracle.json").read_text())
