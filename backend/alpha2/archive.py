"""Historical data from Binance's public archive (official S3 bucket), checksum-verified.

Every zip is checked against the .CHECKSUM file Binance publishes beside it.
Output: one parquet per symbol and dataset, UTC open time index.
"""
from __future__ import annotations
import concurrent.futures as cf, hashlib, io, re, sys, zipfile
from pathlib import Path
import httpx, pandas as pd
from .tls import context

BUCKET = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
UM = "data/futures/um"
KCOLS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
         "quote_volume", "trades", "taker_buy_volume", "taker_buy_quote", "ignore"]


class ChecksumError(RuntimeError):
    pass


def list_keys(client: httpx.Client, prefix: str) -> list[str]:
    keys, marker = [], ""
    while True:
        r = client.get(BUCKET, params={"prefix": prefix, "marker": marker})
        r.raise_for_status()
        page = re.findall(r"<Key>([^<]+)</Key>", r.text)
        keys += [k for k in page if k.endswith(".zip")]
        if "<IsTruncated>true" not in r.text or not page:
            return keys
        marker = page[-1]


def fetch_zip(client: httpx.Client, key: str, cache: Path) -> bytes:
    f = cache / key
    if f.exists():
        return f.read_bytes()          # only verified files are ever cached
    for attempt in range(4):
        try:
            blob = client.get(f"{BUCKET}/{key}").raise_for_status().content
            want = client.get(f"{BUCKET}/{key}.CHECKSUM").raise_for_status().text.split()[0]
            break
        except httpx.HTTPError:
            if attempt == 3:
                raise
    if hashlib.sha256(blob).hexdigest() != want:
        raise ChecksumError(key)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(blob)
    return blob


def read_csv(blob: bytes, names: list[str] | None) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        raw = z.read(z.namelist()[0])
    header = raw[:1].isalpha()         # older files have no header row
    return pd.read_csv(io.BytesIO(raw), header=0 if header else None,
                       names=names if (names and not header) else None)


def _load(keys, cache, names):
    lim = httpx.Limits(max_connections=24)
    with httpx.Client(timeout=60, limits=lim, verify=context()) as c, cf.ThreadPoolExecutor(20) as ex:
        return pd.concat(ex.map(lambda k: read_csv(fetch_zip(c, k, cache), names), keys), ignore_index=True)


def monthly_plus_daily(client, base_m: str, base_d: str) -> list[str]:
    months = list_keys(client, base_m)
    last = re.search(r"(\d{4}-\d{2})\.zip", months[-1]).group(1)
    days = [k for k in list_keys(client, base_d)
            if re.search(r"(\d{4}-\d{2})-\d{2}\.zip", k).group(1) > last]
    return months + days


def build(symbol: str, out: Path, cache: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=60, verify=context()) as c:
        kk = monthly_plus_daily(c, f"{UM}/monthly/klines/{symbol}/5m/", f"{UM}/daily/klines/{symbol}/5m/")
        fk = list_keys(c, f"{UM}/monthly/fundingRate/{symbol}/")
        mk = list_keys(c, f"{UM}/daily/metrics/{symbol}/")
    k = _load(kk, cache, KCOLS)
    k["ts"] = pd.to_datetime(k.open_time, unit="ms", utc=True)
    k = k.drop_duplicates("ts").set_index("ts").sort_index()
    k[["open", "high", "low", "close", "volume", "quote_volume", "taker_buy_volume"]] \
        .astype(float).to_parquet(out / f"{symbol}_5m.parquet")
    f = _load(fk, cache, ["calc_time", "funding_interval_hours", "last_funding_rate"])
    f["ts"] = pd.to_datetime(f.calc_time, unit="ms", utc=True).dt.floor("min")
    f.drop_duplicates("ts").set_index("ts").sort_index()[["last_funding_rate"]].astype(float) \
        .to_parquet(out / f"{symbol}_funding.parquet")
    m = _load(mk, cache, None)
    m["ts"] = pd.to_datetime(m.create_time, utc=True).dt.floor("5min")
    m = m.drop(columns=["create_time", "symbol"]).apply(lambda s: pd.to_numeric(s, errors="coerce") if s.name != "ts" else s)
    m.drop_duplicates("ts").set_index("ts").sort_index().to_parquet(out / f"{symbol}_metrics.parquet")
    print(symbol, len(k), k.index[0], k.index[-1], "funding", len(f), "metrics", len(m), flush=True)


if __name__ == "__main__":
    root = Path(sys.argv[1])
    for s in sys.argv[2:]:
        build(s, root / "parquet", root / "cache")
