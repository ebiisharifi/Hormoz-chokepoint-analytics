"""
Turn the raw downloads into a SQLite star schema.

    python src/build_warehouse.py

Reads everything in data/raw/ plus the hand-curated reference files in
data/reference/, applies sql/schema.sql, loads the dimensions and facts, then
runs a set of data-quality checks and prints the results.

One modelling decision is worth flagging, because getting it wrong silently
doubles every number in the report:

PortWatch publishes six vessel-count columns, but they are not six independent
categories. `n_cargo` is the sum of container, dry bulk, general cargo and roro,
and `n_total` is `n_cargo` plus `n_tanker`. Only the five leaf types are loaded
into fact_transits. The two aggregates are recomputed at query time instead, so
a "total vessels" measure in Power BI is a plain SUM over the fact table and
cannot double count. check_no_double_counting() asserts that relationship holds
in the source data rather than trusting the documentation.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
REFERENCE = ROOT / "data" / "reference"
PROCESSED = ROOT / "data" / "processed"
DB_PATH = PROCESSED / "hormuz.db"
SCHEMA = ROOT / "sql" / "schema.sql"

PROCESSED.mkdir(parents=True, exist_ok=True)

# The five mutually exclusive vessel classes. Deliberately excludes the
# `cargo` and `total` roll-ups - see the module docstring.
VESSEL_TYPES = [
    ("tanker", "Tanker", "Energy", 1),
    ("container", "Container ship", "Containerised", 2),
    ("dry_bulk", "Dry bulk carrier", "Bulk", 3),
    ("general_cargo", "General cargo", "Bulk", 4),
    ("roro", "Roll-on/roll-off", "Vehicles", 5),
]

# How each chokepoint is used in the analysis.
#   focus       - the strait under study
#   alternative - corridors the same Europe/Asia energy trade diverts onto
#   control     - unrelated chokepoints that show what normal traffic did over
#                 the same window, separating a Hormuz shock from a global slump
ANALYSIS_ROLES = {
    "Strait of Hormuz": "focus",
    "Cape of Good Hope": "alternative",
    "Suez Canal": "alternative",
    "Bab el-Mandeb Strait": "alternative",
    "Malacca Strait": "control",
    "Panama Canal": "control",
    "Taiwan Strait": "control",
    "Korea Strait": "control",
    "Bosporus Strait": "control",
    "Dover Strait": "control",
    "Gibraltar Strait": "control",
}

# Crisis windows, derived from data/reference/hormuz_events.csv.
PERIODS = [
    ("Pre-crisis baseline", "baseline", "2019-01-01", "2026-02-27",
     "Seven years of normal operation, used as the counterfactual.", 1),
    ("Closure", "crisis", "2026-02-28", "2026-06-16",
     "Strait declared closed after the airstrikes; traffic collapses.", 2),
    ("Truce and partial reopening", "truce", "2026-06-17", "2026-07-07",
     "Memorandum signed and the strait nominally reopens, but volumes stay far below normal.", 3),
    ("Renewed closure", "crisis", "2026-07-08", None,
     "Truce collapses after renewed attacks on commercial shipping.", 4),
]


# ---------------------------------------------------------------------------
# Dimension builders
# ---------------------------------------------------------------------------

def build_dim_date(start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    dates = pd.date_range(start, end, freq="D")
    return pd.DataFrame({
        "date_key": dates.strftime("%Y%m%d").astype(int),
        "full_date": dates.strftime("%Y-%m-%d"),
        "year": dates.year,
        "quarter": dates.quarter,
        "year_quarter": dates.year.astype(str) + "-Q" + dates.quarter.astype(str),
        "month": dates.month,
        "month_name": dates.strftime("%B"),
        "year_month": dates.strftime("%Y-%m"),
        "day": dates.day,
        "day_of_week": dates.dayofweek,
        "day_name": dates.strftime("%A"),
        "is_weekend": (dates.dayofweek >= 5).astype(int),
        "iso_week": dates.isocalendar().week.astype(int).to_numpy(),
        "day_of_year": dates.dayofyear,
    })


def build_dim_chokepoint(daily: pd.DataFrame, reference: pd.DataFrame | None) -> pd.DataFrame:
    dim = (
        daily[["portid", "portname"]]
        .drop_duplicates()
        .rename(columns={"portname": "chokepoint_name"})
        .sort_values("chokepoint_name")
        .reset_index(drop=True)
    )

    if reference is not None and not reference.empty:
        cols = {c.lower(): c for c in reference.columns}
        lat = cols.get("lat") or cols.get("latitude")
        lon = cols.get("lon") or cols.get("longitude")
        key = cols.get("portid")
        if key and lat and lon:
            geo = reference[[key, lat, lon]].rename(
                columns={key: "portid", lat: "latitude", lon: "longitude"}
            )
            dim = dim.merge(geo.drop_duplicates("portid"), on="portid", how="left")

    for col in ("latitude", "longitude"):
        if col not in dim.columns:
            dim[col] = pd.NA

    dim["analysis_role"] = dim["chokepoint_name"].map(ANALYSIS_ROLES).fillna("other")
    dim["is_focus"] = (dim["analysis_role"] == "focus").astype(int)
    dim.insert(0, "chokepoint_key", range(1, len(dim) + 1))
    return dim[[
        "chokepoint_key", "portid", "chokepoint_name",
        "latitude", "longitude", "analysis_role", "is_focus",
    ]]


def build_dim_vessel_type() -> pd.DataFrame:
    return pd.DataFrame(
        [(i + 1, code, name, cat, order)
         for i, (code, name, cat, order) in enumerate(VESSEL_TYPES)],
        columns=["vessel_type_key", "vessel_type_code",
                 "vessel_type_name", "cargo_category", "sort_order"],
    )


def build_dim_period() -> pd.DataFrame:
    return pd.DataFrame(
        [(i + 1, name, ptype, start, end, desc, order)
         for i, (name, ptype, start, end, desc, order) in enumerate(PERIODS)],
        columns=["period_key", "period_name", "period_type",
                 "start_date", "end_date", "description", "sort_order"],
    )


def build_dim_event(dim_date: pd.DataFrame) -> pd.DataFrame:
    path = REFERENCE / "hormuz_events.csv"
    if not path.exists():
        return pd.DataFrame()

    events = pd.read_csv(path)
    events["event_date"] = pd.to_datetime(events["event_date"]).dt.strftime("%Y-%m-%d")
    events.insert(0, "event_key", range(1, len(events) + 1))
    return events.merge(
        dim_date[["full_date", "date_key"]],
        left_on="event_date", right_on="full_date", how="left",
    ).drop(columns=["full_date"])


# ---------------------------------------------------------------------------
# Fact builders
# ---------------------------------------------------------------------------

def build_fact_transits(
    daily: pd.DataFrame,
    dim_chokepoint: pd.DataFrame,
    dim_vessel_type: pd.DataFrame,
    dim_period: pd.DataFrame,
) -> pd.DataFrame:
    """Unpivot the wide PortWatch table into one row per date/chokepoint/vessel type."""
    leaf_codes = [code for code, *_ in VESSEL_TYPES]

    counts = daily.melt(
        id_vars=["date", "portid"],
        value_vars=[f"n_{c}" for c in leaf_codes],
        var_name="vessel_type_code",
        value_name="vessel_count",
    )
    counts["vessel_type_code"] = counts["vessel_type_code"].str.removeprefix("n_")

    capacity = daily.melt(
        id_vars=["date", "portid"],
        value_vars=[f"capacity_{c}" for c in leaf_codes],
        var_name="vessel_type_code",
        value_name="cargo_capacity",
    )
    capacity["vessel_type_code"] = capacity["vessel_type_code"].str.removeprefix("capacity_")

    fact = counts.merge(capacity, on=["date", "portid", "vessel_type_code"], how="inner")

    fact["date_key"] = pd.to_datetime(fact["date"]).dt.strftime("%Y%m%d").astype(int)
    fact = fact.merge(
        dim_chokepoint[["portid", "chokepoint_key"]], on="portid", how="inner"
    ).merge(
        dim_vessel_type[["vessel_type_code", "vessel_type_key"]],
        on="vessel_type_code", how="inner",
    )

    fact["period_key"] = assign_period(pd.to_datetime(fact["date"]), dim_period)
    fact["vessel_count"] = fact["vessel_count"].fillna(0).astype(int)

    return fact[[
        "date_key", "chokepoint_key", "vessel_type_key",
        "period_key", "vessel_count", "cargo_capacity",
    ]]


def assign_period(dates: pd.Series, dim_period: pd.DataFrame) -> pd.Series:
    """
    Map each date onto the crisis window it falls in.

    The open-ended final period carries end_date = None, which pandas stores as
    NaN. `if row.end_date` would treat that NaN as truthy and produce NaT, and
    every `date <= NaT` comparison is False - so the last period would silently
    match nothing. pd.isna() is the check that actually works here.
    """
    out = pd.Series(pd.NA, index=dates.index, dtype="Int64")
    for row in dim_period.itertuples():
        start = pd.Timestamp(row.start_date)
        end = dates.max() if pd.isna(row.end_date) else pd.Timestamp(row.end_date)
        out = out.mask((dates >= start) & (dates <= end), row.period_key)
    return out


def build_fact_prices(dim_date: pd.DataFrame) -> pd.DataFrame:
    path = RAW / "energy_prices_daily.csv"
    if not path.exists():
        return pd.DataFrame()

    prices = pd.read_csv(path, parse_dates=["date"])
    prices["date_key"] = prices["date"].dt.strftime("%Y%m%d").astype(int)
    prices = prices[prices["date_key"].isin(set(dim_date["date_key"]))]
    return prices[[
        "date_key", "brent_usd_bbl", "wti_usd_bbl", "henry_hub_usd_mmbtu",
    ]].drop_duplicates("date_key")


def build_fact_commodity_monthly() -> pd.DataFrame:
    path = RAW / "worldbank_pinksheet_monthly.csv"
    if not path.exists():
        return pd.DataFrame()

    wide = pd.read_csv(path, parse_dates=["period"])
    long = wide.melt(id_vars=["period"], var_name="commodity_unit", value_name="price")
    long = long[long["price"].notna()]

    # Column headers look like "Crude oil, Brent ($/bbl)" - split the unit back out.
    extracted = long["commodity_unit"].str.extract(r"^(?P<commodity>.*?)\s*\((?P<unit>[^()]*)\)$")
    long["commodity"] = extracted["commodity"].fillna(long["commodity_unit"])
    long["unit"] = extracted["unit"]
    long["year_month"] = long["period"].dt.strftime("%Y-%m")
    long["price"] = pd.to_numeric(long["price"], errors="coerce")

    return (
        long[long["price"].notna()][["year_month", "commodity", "unit", "price"]]
        .drop_duplicates(["year_month", "commodity"])
        .reset_index(drop=True)
    )


# ---------------------------------------------------------------------------
# Data quality
# ---------------------------------------------------------------------------

def check_no_double_counting(daily: pd.DataFrame) -> tuple[bool, str]:
    """
    Confirm the roll-up columns really are roll-ups.

    If this fails, the leaf columns do not partition the fleet and loading only
    the leaves would understate traffic. Better to fail loudly here than to ship
    a dashboard whose totals quietly disagree with the source.
    """
    leaves = ["n_container", "n_dry_bulk", "n_general_cargo", "n_roro"]
    cargo_ok = (daily[leaves].sum(axis=1) == daily["n_cargo"]).all()
    total_ok = ((daily["n_cargo"] + daily["n_tanker"]) == daily["n_total"]).all()

    if cargo_ok and total_ok:
        return True, "n_cargo and n_total are exact roll-ups of the leaf columns"
    bad_cargo = int((daily[leaves].sum(axis=1) != daily["n_cargo"]).sum())
    bad_total = int(((daily["n_cargo"] + daily["n_tanker"]) != daily["n_total"]).sum())
    return False, f"roll-up mismatch: {bad_cargo} cargo rows, {bad_total} total rows"


def run_quality_checks(conn: sqlite3.Connection, daily: pd.DataFrame) -> bool:
    print("\nData quality checks")
    print("-" * 72)

    checks: list[tuple[str, bool, str]] = []

    ok, detail = check_no_double_counting(daily)
    checks.append(("vessel type columns do not double count", ok, detail))

    q = lambda sql: conn.execute(sql).fetchone()[0]

    orphans = q("""
        SELECT COUNT(*) FROM fact_transits f
        LEFT JOIN dim_date d ON d.date_key = f.date_key
        WHERE d.date_key IS NULL
    """)
    checks.append(("every fact row joins to dim_date", orphans == 0, f"{orphans} orphans"))

    negatives = q("SELECT COUNT(*) FROM fact_transits WHERE vessel_count < 0")
    checks.append(("no negative vessel counts", negatives == 0, f"{negatives} rows"))

    unperiod = q("SELECT COUNT(*) FROM fact_transits WHERE period_key IS NULL")
    checks.append(("every fact row lands in a period", unperiod == 0, f"{unperiod} rows"))

    fact_total = q("SELECT SUM(vessel_count) FROM fact_transits")
    source_total = int(daily["n_total"].sum())
    match = fact_total == source_total
    checks.append((
        "warehouse total equals source total",
        match,
        f"warehouse {fact_total:,} vs source {source_total:,}",
    ))

    gaps = q("""
        SELECT COUNT(*) FROM (
            SELECT c.chokepoint_name, COUNT(DISTINCT f.date_key) AS days
            FROM fact_transits f
            JOIN dim_chokepoint c ON c.chokepoint_key = f.chokepoint_key
            GROUP BY c.chokepoint_name
            HAVING days < (SELECT COUNT(DISTINCT date_key) FROM fact_transits) * 0.95
        )
    """)
    checks.append(("all chokepoints have near-complete coverage", gaps == 0,
                   f"{gaps} chokepoints below 95% of days"))

    for name, ok, detail in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}]  {name:<45} {detail}")

    return all(ok for _, ok, _ in checks)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    daily_path = RAW / "portwatch_chokepoints_daily.csv"
    if not daily_path.exists():
        print(f"Missing {daily_path}. Run src/fetch_data.py first.", file=sys.stderr)
        return 1

    print(f"Building {DB_PATH}\n")

    daily = pd.read_csv(daily_path, parse_dates=["date"])
    print(f"  source: {len(daily):,} daily rows, "
          f"{daily['portname'].nunique()} chokepoints, "
          f"{daily['date'].min():%Y-%m-%d} to {daily['date'].max():%Y-%m-%d}")

    ref_path = RAW / "portwatch_chokepoints_reference.csv"
    reference = pd.read_csv(ref_path) if ref_path.exists() else None

    dim_date = build_dim_date(daily["date"].min(), daily["date"].max())
    dim_chokepoint = build_dim_chokepoint(daily, reference)
    dim_vessel_type = build_dim_vessel_type()
    dim_period = build_dim_period()
    dim_event = build_dim_event(dim_date)

    fact_transits = build_fact_transits(daily, dim_chokepoint, dim_vessel_type, dim_period)
    fact_prices = build_fact_prices(dim_date)
    fact_commodity = build_fact_commodity_monthly()

    DB_PATH.unlink(missing_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))

    tables = {
        "dim_date": dim_date,
        "dim_chokepoint": dim_chokepoint,
        "dim_vessel_type": dim_vessel_type,
        "dim_period": dim_period,
        "dim_event": dim_event,
        "fact_transits": fact_transits,
        "fact_prices": fact_prices,
        "fact_commodity_monthly": fact_commodity,
    }

    print("\nLoading tables")
    print("-" * 72)
    for name, df in tables.items():
        if df is None or df.empty:
            print(f"  {name:<24} skipped (no data)")
            continue
        df.to_sql(name, conn, if_exists="append", index=False)
        print(f"  {name:<24} {len(df):>9,} rows")

    conn.commit()
    passed = run_quality_checks(conn, daily)

    conn.execute("ANALYZE")
    conn.commit()
    size_mb = DB_PATH.stat().st_size / 1e6
    conn.close()

    print("-" * 72)
    print(f"\n{DB_PATH.name} built ({size_mb:.1f} MB)")
    if not passed:
        print("\nOne or more quality checks failed - review before using.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
