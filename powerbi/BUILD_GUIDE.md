# Building the Power BI report

Everything Power BI needs is already exported to `powerbi/data/` by
`python src/export_powerbi.py`. This guide covers loading it, wiring the model,
writing the measures and laying out the pages.

Time to build: about 45 minutes.

---

## 1. Load the data

Power BI Desktop → **Get Data → Text/CSV**, and load these seven files:

| File | Type | Rows |
|---|---|---|
| `dim_date.csv` | dimension | 2,785 |
| `dim_chokepoint.csv` | dimension | 28 |
| `dim_vessel_type.csv` | dimension | 5 |
| `dim_period.csv` | dimension | 4 |
| `dim_event.csv` | dimension | 14 |
| `fact_transits.csv` | fact | 389,900 |
| `fact_prices.csv` | fact | 1,989 |

Skip `flat_transits.csv`. It is a denormalised convenience copy for anyone who
wants to explore in Excel, and loading it alongside the star schema would double
the row count for no benefit.

In Power Query, set `full_date` in `dim_date` to **Date** and confirm every
`*_key` column came in as **Whole Number**. Power BI sometimes types a key
column as text, and a text-to-number relationship silently fails to filter.

---

## 2. Mark the date table

Select `dim_date` → **Table tools → Mark as date table** → date column
`full_date`.

Do not skip this. Without it, the time intelligence functions below
(`SAMEPERIODLASTYEAR`, `DATESINPERIOD`) return blanks rather than an error,
which is a genuinely annoying thing to debug.

---

## 3. Relationships

In **Model view**, create these. All are one-to-many, single direction, from the
dimension to the fact:

| From | To | Cardinality |
|---|---|---|
| `dim_date[date_key]` | `fact_transits[date_key]` | 1 → * |
| `dim_chokepoint[chokepoint_key]` | `fact_transits[chokepoint_key]` | 1 → * |
| `dim_vessel_type[vessel_type_key]` | `fact_transits[vessel_type_key]` | 1 → * |
| `dim_period[period_key]` | `fact_transits[period_key]` | 1 → * |
| `dim_date[date_key]` | `fact_prices[date_key]` | 1 → * |
| `dim_date[date_key]` | `dim_event[date_key]` | 1 → * |

Leave cross-filtering as **Single**. Bidirectional filtering on a star schema
creates ambiguous filter paths, and the errors it produces show up much later,
in a measure that looks unrelated.

Hide these from report view so the field list stays readable: every `*_key`
column, plus `dim_chokepoint[portid]` and `dim_date[date_key]`.

Sort columns: set `dim_vessel_type[vessel_type_name]` to sort by `sort_order`,
`dim_period[period_name]` by `sort_order`, and `dim_date[month_name]` by
`dim_date[month]`. Otherwise months come out alphabetically, starting in April.

---

## 4. Measures

Create a blank table called `_Measures` (**Enter Data**, no rows) and put them
all there, so they group together at the top of the field list.

### Core

```dax
Total Transits = SUM ( fact_transits[vessel_count] )
```

```dax
Days in Context = DISTINCTCOUNT ( fact_transits[date_key] )
```

```dax
Transits per Day =
DIVIDE ( [Total Transits], [Days in Context] )
```

```dax
Tanker Transits =
CALCULATE (
    [Total Transits],
    dim_vessel_type[vessel_type_code] = "tanker"
)
```

```dax
Tanker Share % =
DIVIDE ( [Tanker Transits], [Total Transits] )
```

### Baseline comparison

The baseline is the pre-crisis daily average for whatever chokepoint is in
context. `ALL` on the date and period tables removes the report's own date
filter so the baseline stays fixed while the rest of the page moves. That is
the whole point of the measure, and it is the piece people usually get wrong.

```dax
Baseline per Day =
CALCULATE (
    [Transits per Day],
    ALL ( dim_date ),
    ALL ( dim_period ),
    dim_period[period_type] = "baseline"
)
```

```dax
vs Baseline % =
VAR Current = [Transits per Day]
VAR Base = [Baseline per Day]
RETURN
    DIVIDE ( Current - Base, Base )
```

```dax
Pct of Normal =
DIVIDE ( [Transits per Day], [Baseline per Day] )
```

```dax
Lost Transits =
VAR Gap = [Baseline per Day] - [Transits per Day]
RETURN
    MAX ( Gap * [Days in Context], 0 )
```

### Time intelligence

```dax
Transits per Day LY =
CALCULATE (
    [Transits per Day],
    SAMEPERIODLASTYEAR ( dim_date[full_date] )
)
```

```dax
YoY % =
DIVIDE (
    [Transits per Day] - [Transits per Day LY],
    [Transits per Day LY]
)
```

```dax
Transits 7D Avg =
AVERAGEX (
    DATESINPERIOD ( dim_date[full_date], MAX ( dim_date[full_date] ), -7, DAY ),
    [Transits per Day]
)
```

```dax
Transits 30D Avg =
AVERAGEX (
    DATESINPERIOD ( dim_date[full_date], MAX ( dim_date[full_date] ), -30, DAY ),
    [Transits per Day]
)
```

### Prices

```dax
Avg Brent = AVERAGE ( fact_prices[brent_usd_bbl] )
```

```dax
Brent vs Pre-Crisis % =
VAR PreCrisis =
    CALCULATE (
        [Avg Brent],
        ALL ( dim_date ),
        dim_date[full_date] >= DATE ( 2025, 9, 1 )
            && dim_date[full_date] < DATE ( 2026, 2, 28 )
    )
RETURN
    DIVIDE ( [Avg Brent] - PreCrisis, PreCrisis )
```

### Status formatting

Drive the KPI card colour from this rather than a hardcoded rule, so the
threshold lives in one place:

```dax
Traffic Status =
VAR Pct = [Pct of Normal]
RETURN
    SWITCH (
        TRUE (),
        Pct >= 0.90, "Normal",
        Pct >= 0.50, "Degraded",
        Pct >= 0.25, "Severe",
        "Critical"
    )
```

---

## 5. Page layout

### Page 1: Executive summary

A filter row across the top, KPI cards under it, then the hero chart.

**Slicers (one row, top):** `dim_date[full_date]` as a between-slicer,
`dim_chokepoint[chokepoint_name]` as a dropdown defaulted to Strait of Hormuz,
`dim_vessel_type[vessel_type_name]` as a dropdown.

**KPI cards (row of five):**

| Card | Measure | Format |
|---|---|---|
| Traffic today | `Transits per Day` | 1 decimal |
| Share of normal | `Pct of Normal` | percent, 0 dp |
| Change vs baseline | `vs Baseline %` | percent, 1 dp |
| Transits never made | `Lost Transits` | whole number |
| Brent | `Avg Brent` | currency, 2 dp |

**Main visual:** line chart, `dim_date[full_date]` on the axis,
`Transits 7D Avg` as the value. Add a constant line at the value of
`Baseline per Day` and label it "pre-crisis normal".

**Below it:** a table of `dim_event[event_date]`, `headline` and `severity`,
filtered to the visible date range, so the reader can tie a movement in the line
to what happened that day.

### Page 2: Chokepoint comparison

Bar chart of `vs Baseline %` by `dim_chokepoint[chokepoint_name]`, sorted
ascending, with `dim_chokepoint[analysis_role]` on the legend. This is the
visual that shows the collapse is specific to Hormuz, since control chokepoints sit
at roughly zero while Hormuz sits near −92%.

Add a matrix: chokepoints down the rows, `dim_period[period_name]` across the
columns, `Transits per Day` in the values.

### Page 3: Vessel mix

100% stacked column of `Total Transits` by `dim_period[period_name]`, with
`dim_vessel_type[vessel_type_name]` on the legend, to show composition rather
than level. Beside it, a clustered bar of `Transits per Day` split by period, so
the absolute collapse is visible too. Share alone would hide it.

### Page 4: Detail table

A table at date grain: date, chokepoint, vessel type, `Total Transits`,
`Pct of Normal`, `YoY %`. Turn on conditional formatting on `Pct of Normal`
using a single-hue blue ramp. This page is the accessible twin of the charts:
every value on the report is readable as a number here.

---

## 6. Formatting notes

- One accent colour for the series in focus; grey for context and controls.
  Eight-colour categorical palettes on a report about one chokepoint bury the
  point.
- Turn off visual borders and shadows. Use whitespace to group instead.
- Gridlines: light grey, solid. Turn off vertical gridlines entirely.
- Never put two measures on two y-axes in one chart. If transits and Brent need
  to sit together, index both to 100 at a common date, exactly as
  `outputs/figures/04_transits_vs_brent_indexed.png` does.
- Set every percentage measure's format string in the model, not per visual, so
  it stays consistent when the field is reused.

---

## 7. Refreshing

Re-run the pipeline, then hit Refresh in Power BI:

```bash
python src/fetch_data.py && python src/build_warehouse.py && python src/export_powerbi.py
```

PortWatch updates weekly, on Tuesdays.
