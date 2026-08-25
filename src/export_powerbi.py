"""
Export the warehouse as Power BI-ready CSVs.

    python src/export_powerbi.py

Power BI Desktop can connect straight to the SQLite file with an ODBC driver,
but that means anyone opening the report needs the driver installed. Flat CSVs
in a folder are the version that just works: Get Data > Folder, and the model
loads with the relationships already implied by the key columns.

Everything lands in powerbi/data/. See powerbi/BUILD_GUIDE.md for the model
setup, the DAX measures and the page layout.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "processed" / "hormuz.db"
OUT = ROOT / "powerbi" / "data"
OUT.mkdir(parents=True, exist_ok=True)

# Dimensions first, then facts - the order the model should be loaded in.
TABLES = [
    "dim_date",
    "dim_chokepoint",
    "dim_vessel_type",
    "dim_period",
    "dim_event",
    "fact_transits",
    "fact_prices",
    "fact_commodity_monthly",
]


def main() -> int:
    if not DB_PATH.exists():
        print("Run src/build_warehouse.py first.")
        return 1

    conn = sqlite3.connect(DB_PATH)
    print(f"Exporting to {OUT}\n")

    total_rows = 0
    for table in TABLES:
        try:
            df = pd.read_sql_query(f"SELECT * FROM {table}", conn)
        except pd.errors.DatabaseError:
            print(f"  {table:<26} skipped (not in database)")
            continue

        path = OUT / f"{table}.csv"
        df.to_csv(path, index=False, encoding="utf-8-sig")
        total_rows += len(df)
        size_kb = path.stat().st_size / 1024
        print(f"  {table:<26} {len(df):>9,} rows   {size_kb:>8,.0f} KB")

    # A single wide table for anyone who would rather not build a model at all.
    flat = pd.read_sql_query(
        """
        SELECT transit_date, year, quarter, year_month, month_name,
               chokepoint_name, analysis_role, vessel_type_name, cargo_category,
               period_name, period_type, vessel_count, cargo_capacity
        FROM v_transits
        """,
        conn,
    )
    flat.to_csv(OUT / "flat_transits.csv", index=False, encoding="utf-8-sig")
    print(f"  {'flat_transits (denormalised)':<26} {len(flat):>9,} rows")

    conn.close()
    print(f"\n{total_rows:,} rows exported across {len(TABLES)} tables")
    print("Next: open Power BI Desktop, Get Data > Folder, point it at powerbi/data")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
