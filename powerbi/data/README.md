# Power BI source data

This folder is empty on a fresh clone. The CSVs are about 56 MB and rebuild in a
few seconds, so they are not committed.

Generate them:

```bash
python src/build_warehouse.py && python src/export_powerbi.py
```

That writes the star-schema tables Power BI expects:

| File | Rows |
|---|---|
| `dim_date.csv` | 2,785 |
| `dim_chokepoint.csv` | 28 |
| `dim_vessel_type.csv` | 5 |
| `dim_period.csv` | 4 |
| `dim_event.csv` | 14 |
| `fact_transits.csv` | 389,900 |
| `fact_prices.csv` | 1,989 |
| `fact_commodity_monthly.csv` | 49,827 |
| `flat_transits.csv` | 389,900 (denormalised, for Excel) |

Then follow [`../BUILD_GUIDE.md`](../BUILD_GUIDE.md).
