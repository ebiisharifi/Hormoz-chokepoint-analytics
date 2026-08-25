"""
Download every dataset this project uses.

All four sources are free and open. None of them need an API key or a login,
so anyone who clones this repo can rebuild the whole analysis from scratch:

    python src/fetch_data.py

Sources
-------
1. IMF PortWatch - daily chokepoint transit calls
   Satellite AIS vessel tracking, published by the IMF with Oxford's
   Environmental Change Institute. Daily ship counts and cargo capacity
   through 28 maritime chokepoints, including the Strait of Hormuz.
   https://portwatch.imf.org

2. IMF PortWatch - chokepoint reference table
   Coordinates and descriptions for those 28 chokepoints.

3. FRED (Federal Reserve Bank of St. Louis) - daily energy prices
   Brent, WTI and Henry Hub natural gas.
   https://fred.stlouisfed.org

4. World Bank "Pink Sheet" - monthly commodity prices
   Long-run monthly benchmark prices for crude, LNG and related commodities.
   https://www.worldbank.org/en/research/commodity-markets

Raw files land in data/raw/ exactly as downloaded. Nothing is cleaned here -
that happens in build_warehouse.py - so the raw folder always shows what the
publisher actually served on the day it was pulled.

A note on the PortWatch download
--------------------------------
The obvious way to read an ArcGIS feature service is its /query endpoint, but
that caps every response at 1000 features, so the 78,000-row chokepoint table
needs 78 paged requests. PortWatch's ArcGIS organisation enforces a rate limit
of 6000 request units per minute *across all of its users*, which means a long
paged pull gets throttled by other people's traffic and reliably dies partway
through. It also reports the throttle as HTTP 200 with an error object in the
body, so a normal retry adapter never sees it.

The Hub download API is the supported bulk path: ask for the whole layer as
CSV, wait for the cached export, then fetch it in a single request. One call
instead of seventy-eight, and no rate limit.
"""

from __future__ import annotations

import io
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

RAW = Path(__file__).resolve().parents[1] / "data" / "raw"
RAW.mkdir(parents=True, exist_ok=True)

# ArcGIS item ids for the two PortWatch feature services we read.
CHOKEPOINT_ITEM_ID = "3da2b9ca97684916b75c4013f95d18ab"      # Daily_Chokepoints_Data
CHOKEPOINT_REF_ITEM_ID = "fa9a5800b0ee4855af8b2944ab1e07af"  # PortWatch_chokepoints_database
HUB_DOWNLOAD = "https://hub.arcgis.com/api/download/v1/items/{item_id}/csv"

# FRED serves plain CSV from this endpoint with no key attached.
FRED_SERIES = {
    "brent_usd_bbl": "DCOILBRENTEU",     # Europe Brent spot, USD/barrel
    "wti_usd_bbl": "DCOILWTICO",         # WTI spot, USD/barrel
    "henry_hub_usd_mmbtu": "DHHNGSP",    # Henry Hub natural gas, USD/MMBtu
}
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"

WORLD_BANK_PINK_SHEET = (
    "https://thedocs.worldbank.org/en/doc/"
    "18675f1d1639c7a34d463f59263ba0a2-0050012025/related/"
    "CMO-Historical-Data-Monthly.xlsx"
)

TIMEOUT = 180


def session_with_retries() -> requests.Session:
    """A requests session that retries on the flaky server errors these APIs throw."""
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry

    retry = Retry(
        total=5,
        backoff_factor=1.5,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
    )
    s = requests.Session()
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.headers.update({"User-Agent": "hormuz-chokepoint-analytics/1.0"})
    return s


def download_hub_csv(
    session: requests.Session, item_id: str, label: str, max_wait: int = 600
) -> pd.DataFrame:
    """
    Pull a whole ArcGIS layer through the Hub bulk export.

    The first call asks Hub to prepare a CSV of the layer. If an export is
    already cached it comes back ready immediately; otherwise Hub builds one and
    we poll until it is. Either way the actual data arrives in a single request.
    """
    url = HUB_DOWNLOAD.format(item_id=item_id)
    params = {"redirect": "false", "layers": "0"}

    deadline = time.time() + max_wait
    result_url = None
    while time.time() < deadline:
        resp = session.get(url, params=params, timeout=TIMEOUT)
        resp.raise_for_status()
        payload = resp.json()

        status = payload.get("status")
        if status in {"Completed", "ready"} and payload.get("resultUrl"):
            result_url = payload["resultUrl"]
            break
        if status == "Failed":
            raise RuntimeError(f"{label}: Hub export failed - {payload}")

        print(f"  {label}: export {status}, waiting...")
        time.sleep(10)

    if not result_url:
        raise TimeoutError(f"{label}: export not ready within {max_wait}s")

    data = session.get(result_url, timeout=TIMEOUT)
    data.raise_for_status()
    print(f"  {label}: downloaded {len(data.content) / 1e6:.1f} MB in one request")
    return pd.read_csv(io.BytesIO(data.content))


def fetch_portwatch(session: requests.Session) -> None:
    """Daily transit counts plus the chokepoint reference table."""
    print("IMF PortWatch")

    daily = download_hub_csv(session, CHOKEPOINT_ITEM_ID, "daily transits")
    daily = daily.drop(columns=["ObjectId"], errors="ignore")
    # Hub serves dates as yyyy/mm/dd.
    daily["date"] = pd.to_datetime(daily["date"], format="mixed")
    daily = daily.sort_values(["portname", "date"]).reset_index(drop=True)

    out = RAW / "portwatch_chokepoints_daily.csv"
    daily.to_csv(out, index=False)
    print(f"  saved {out.name}  ({len(daily):,} rows, "
          f"{daily['portname'].nunique()} chokepoints, "
          f"{daily['date'].min():%Y-%m-%d} to {daily['date'].max():%Y-%m-%d})")

    # Same bulk route for the reference table. It is only 28 rows and would fit
    # in one /query response, but that endpoint shares the organisation-wide
    # rate limit and fails whenever the quota happens to be busy.
    ref = download_hub_csv(session, CHOKEPOINT_REF_ITEM_ID, "chokepoint reference")
    ref = ref.drop(columns=["ObjectId"], errors="ignore")
    out = RAW / "portwatch_chokepoints_reference.csv"
    ref.to_csv(out, index=False)
    print(f"  saved {out.name}  ({len(ref):,} rows)")


def fetch_fred(session: requests.Session) -> None:
    """Daily energy benchmark prices, one CSV per series then merged wide."""
    print("FRED energy prices")

    frames = []
    for name, series_id in FRED_SERIES.items():
        resp = session.get(FRED_CSV.format(series_id=series_id), timeout=TIMEOUT)
        resp.raise_for_status()

        df = pd.read_csv(io.StringIO(resp.text))
        df.columns = ["date", name]
        df["date"] = pd.to_datetime(df["date"])
        # FRED marks non-trading days with "." - make them proper nulls.
        df[name] = pd.to_numeric(df[name], errors="coerce")
        frames.append(df.set_index("date"))
        print(f"  {series_id:<14} {name:<22} {len(df):,} rows")

    prices = pd.concat(frames, axis=1, sort=False).sort_index()
    prices.index.name = "date"
    out = RAW / "energy_prices_daily.csv"
    prices.to_csv(out)
    print(f"  saved {out.name}  ({len(prices):,} rows, "
          f"{prices.index.min():%Y-%m-%d} to {prices.index.max():%Y-%m-%d})")


def fetch_world_bank(session: requests.Session) -> None:
    """
    World Bank Pink Sheet monthly commodity prices.

    The workbook has a header block above the data, so the sheet is read with no
    header and then reassembled by hand.
    """
    print("World Bank Pink Sheet")

    resp = session.get(WORLD_BANK_PINK_SHEET, timeout=TIMEOUT)
    resp.raise_for_status()

    xlsx = io.BytesIO(resp.content)
    raw = pd.read_excel(xlsx, sheet_name="Monthly Prices", header=None)

    # Row 4 holds the commodity names, row 5 the units, data starts at row 6.
    names = raw.iloc[4].tolist()
    units = raw.iloc[5].tolist()
    columns = ["period"] + [
        f"{str(n).strip()} ({str(u).strip()})" if pd.notna(u) else str(n).strip()
        for n, u in zip(names[1:], units[1:])
    ]

    data = raw.iloc[6:].copy()
    data.columns = columns
    data = data[data["period"].notna()]
    # Periods look like "1960M01" - convert to a real month timestamp.
    data["period"] = pd.to_datetime(
        data["period"].astype(str).str.replace("M", "-", regex=False),
        format="%Y-%m",
        errors="coerce",
    )
    data = data[data["period"].notna()].reset_index(drop=True)

    out = RAW / "worldbank_pinksheet_monthly.csv"
    data.to_csv(out, index=False)
    print(f"  saved {out.name}  ({len(data):,} rows, {len(data.columns) - 1} commodities, "
          f"{data['period'].min():%Y-%m} to {data['period'].max():%Y-%m})")


def write_manifest() -> None:
    """Record what was downloaded and when, so results stay traceable."""
    files = sorted(RAW.glob("*.csv"))
    manifest = {
        "downloaded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sources": {
            "imf_portwatch": "https://portwatch.imf.org",
            "fred": "https://fred.stlouisfed.org",
            "world_bank_pink_sheet": (
                "https://www.worldbank.org/en/research/commodity-markets"
            ),
        },
        "files": [
            {
                "name": f.name,
                "bytes": f.stat().st_size,
                "rows": sum(1 for _ in f.open(encoding="utf-8")) - 1,
            }
            for f in files
        ],
    }
    out = RAW / "manifest.json"
    out.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"\nsaved {out.name}")


def main() -> int:
    session = session_with_retries()
    print(f"Downloading to {RAW}\n")

    steps = [
        ("IMF PortWatch", fetch_portwatch),
        ("FRED", fetch_fred),
        ("World Bank", fetch_world_bank),
    ]

    failures = []
    for label, fn in steps:
        try:
            fn(session)
        except Exception as exc:  # keep going so one dead source doesn't block the rest
            failures.append(label)
            print(f"  FAILED {label}: {exc}", file=sys.stderr)
        print()

    write_manifest()

    if failures:
        print(f"\nFinished with failures: {', '.join(failures)}", file=sys.stderr)
        return 1
    print("\nAll sources downloaded.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
