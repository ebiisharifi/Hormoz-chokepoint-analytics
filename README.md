# Strait of Hormuz: Chokepoint Risk and Supply Chain Analytics

About a fifth of the world's petroleum liquids moves through the Strait of Hormuz. It
closed on 28 February 2026 and has stayed closed.

I wanted to see what the shipping data actually showed, so I built this. It pulls daily
satellite vessel tracking from the IMF, loads it into a SQL warehouse, and answers the
questions a supply chain analyst gets asked: how big is the disruption, is it specific to
this route, what does it cost, and how much buffer should we hold if it happens again.

![Daily transits through the Strait of Hormuz](outputs/figures/01_hormuz_daily_transits.png)

## What the data shows

| | |
|---|---|
| Normal traffic, 2019 to 2026 | 75.0 vessels a day (2,615 days) |
| Traffic since the closure | 6.0 vessels a day (170 days) |
| Drop | 91.9%, 95% CI 90.3% to 93.4% |
| Tankers only | 94.0% (45.0 down to 2.7 a day) |
| Transits that never happened | 11,722 |
| Traffic in the last 30 days | 4.8% of normal |
| Brent crude | $66.03, peaking at $138.21 |

Half the traffic was gone within four days. Ninety percent within seven. There was a day
with zero recorded transits on 4 March 2026. Five and a half months later it is still
running at roughly one twentieth of normal.

### Checking it was actually Hormuz

A 92% fall only means something if shipping elsewhere held up, so I compared against
chokepoints far enough away to be unaffected.

| Group | Change vs baseline |
|---|---|
| Strait of Hormuz | 91.9% down |
| Alternative corridors | 0.8% up |
| Controls (Malacca, Panama, Taiwan, Korea, Bosporus, Dover, Gibraltar) | 0.6% down |

The controls moved less than one percent over the same window. Global shipping carried on
as normal and this one route stopped. That gives an excess drop of 91.3 percentage points
attributable to Hormuz.

![Chokepoint comparison](outputs/figures/03_chokepoint_comparison.png)

Cape of Good Hope traffic went up 55%, which is the clearest sign in the data that cargo
was taking the long way round Africa instead.

### The cargo could not reroute

This changes what you can do about it. Cargo stuck at Hormuz mostly cannot reroute,
because the Persian Gulf has only one sea exit. That is what makes it a chokepoint.

The only real bypass is overland. The Saudi East-West pipeline to Yanbu and the UAE line
to Fujairah carry 6.8 million barrels a day between them, about 34% of normal flow.
Everything else has to be bought from somewhere further away.

Priced against published Cape reroute economics, that comes to around $23 million a day,
or $4.0 billion over the 170 days so far. War risk insurance went to 3.2 times pre-crisis
rates, which adds roughly $250,000 per large tanker transit on top.

### What a closure costs

I ran a Monte Carlo over closure length, crude price uplift and freight uplift for an
importer taking 50,000 barrels a day.

| | Incremental cost |
|---|---|
| Median (P50) | $276m |
| P90 | $671m |
| P95 | $853m |
| P99 | $1,322m |

![Monte Carlo exposure](outputs/figures/06_monte_carlo_exposure.png)

The distribution is heavily skewed right, and that is the useful part. Planning against
the average understates the P95 outcome by about three times. The risk sits in the tail,
so any buffer needs to be sized against a percentile rather than a mean.

## Dashboard

[View the live dashboard](https://ebiisharifi.github.io/hormuz-chokepoint-analytics/dashboard/)

The source is [`dashboard/index.html`](dashboard/index.html), a single self-contained file
with no server and no dependencies. GitHub shows the HTML source when you click it, so use
the link above or download it and open it in a browser.

Filters for chokepoint, tankers only and time range drive every chart at once. The charts
have hover tooltips, the event log connects movements in the line to dated events, and
there is a dark mode toggle. Every charted value is also in the tables underneath.

For Power BI, [`powerbi/BUILD_GUIDE.md`](powerbi/BUILD_GUIDE.md) covers the model, the DAX
measures and the page layout. Run `src/export_powerbi.py` to generate the CSVs it uses.

## Data sources

All four are free and open. None need an API key or a login, so this rebuilds from scratch
on a clean clone.

| Source | What it gives | Coverage |
|---|---|---|
| [IMF PortWatch](https://portwatch.imf.org) | Daily vessel transits and cargo capacity by ship type across 28 chokepoints, from satellite AIS | 2019-01-01 to 2026-08-16, 77,980 rows |
| [FRED](https://fred.stlouisfed.org) | Daily Brent, WTI and Henry Hub gas prices | 1986 to 2026 |
| [World Bank Pink Sheet](https://www.worldbank.org/en/research/commodity-markets) | Monthly prices for 71 commodities | 1960 to 2025 |
| Event timeline | 14 dated crisis events, each with a source | 2026 |

Two files are compiled by hand rather than downloaded, and both cite their sources:

- [`data/reference/hormuz_events.csv`](data/reference/hormuz_events.csv), the crisis
  timeline, one row per event with a source URL.
- [`data/reference/model_assumptions.csv`](data/reference/model_assumptions.csv), every
  published figure the cost models use. I kept these out of the scripts on purpose so you
  can see where each number came from.

None of the data is simulated. The transit counts are measured vessel movements.

## How it runs

```
src/fetch_data.py        downloads all four sources into data/raw/
src/build_warehouse.py   builds data/processed/hormuz.db
src/analysis.py          writes outputs/findings.json and the result tables
src/make_figures.py      writes outputs/figures/
src/build_dashboard.py   writes dashboard/index.html
src/export_powerbi.py    writes powerbi/data/
```

All of it:

```bash
python src/fetch_data.py && python src/build_warehouse.py && python src/analysis.py && python src/make_figures.py && python src/build_dashboard.py && python src/export_powerbi.py
```

### Warehouse

A star schema in SQLite, one fact table at date by chokepoint by vessel type (389,900
rows) with conformed dimensions around it.

```
fact_transits ──┬── dim_date         (2,785 days)
                ├── dim_chokepoint   (28, tagged focus / alternative / control)
                ├── dim_vessel_type  (5)
                └── dim_period       (4 crisis windows)
fact_prices ────── dim_date
```

Six data quality checks run on every build and the build fails if any of them break. One
is worth explaining.

PortWatch publishes six vessel count columns, but they are not six separate categories.
`n_cargo` is the sum of container, dry bulk, general cargo and roro, and `n_total` is
`n_cargo` plus `n_tanker`. Loading all six would double every number in the report. I load
only the five leaf types, and one of the checks confirms the roll-up relationship really
holds in the source data instead of trusting the documentation. The warehouse total
reconciles exactly to the source at 5,472,135 transits.

### SQL

Six files in [`sql/analysis/`](sql/analysis/), each one commented with the business
question it answers.

| File | Question |
|---|---|
| `01_baseline_traffic_profile.sql` | What does normal look like, and is it stable enough to use as a baseline? |
| `02_disruption_impact.sql` | How far did traffic fall, how fast, and has any of it returned? |
| `03_chokepoint_substitution.sql` | Did the cargo reroute or did it stop? (difference-in-differences) |
| `04_rolling_trend_and_anomalies.sql` | Could a monitoring rule have caught this? (control charts, streak detection) |
| `05_price_impact_and_vessel_mix.sql` | What did it cost, and what changed about the cargo? |
| `06_exposure_and_recovery.sql` | How many barrels sit behind it, and which other chokepoints carry similar risk? |

Window functions, rolling aggregates, gaps-and-islands streak detection, and a Pearson
correlation built from component sums because SQLite has no `CORR()`.

## Two things I had to correct

Daily transits and the Brent price correlate at +0.31 across the baseline period. That
looked interesting until I thought about it, because there is no mechanism by which tanker
counts move the oil price day to day in normal conditions. Both series just trend over
seven years, and correlating two trending series mostly measures the trend. On first
differences the baseline correlation is +0.002, which is the honest answer. I report both.

I also costed the lost transits as rerouted voyages at first. That was wrong, since cargo
at Hormuz has nowhere to reroute to. The model now prices replacement sourcing from more
distant suppliers, net of the pipeline volume that genuinely does bypass the strait.

## Repository layout

```
data/
  raw/           downloaded as served, with a manifest of timestamps
  reference/     event timeline and model assumptions, both sourced
  processed/     hormuz.db
sql/
  schema.sql     star schema DDL
  analysis/      six analysis files
src/             the six pipeline steps
outputs/
  findings.json  every headline number
  tables/        result tables
  figures/       charts
dashboard/       self-contained HTML dashboard
powerbi/
  BUILD_GUIDE.md model, DAX measures, page layout
docs/            executive summary
```

## Running it

Python 3.11 or later.

```bash
pip install -r requirements.txt
```

PortWatch updates weekly on Tuesdays, so re-running `fetch_data.py` picks up new data.

## Limitations

Transit counts are vessel movements, not measured cargo volumes. The barrel and dollar
figures are estimates built on published averages and I have labelled them as such.

The 2026-08 bar in the recovery chart covers 16 days rather than a full month.

The baseline runs from 2019 to 2026 and includes the pandemic. Year by year figures in
`01_baseline_traffic_profile.sql` show how much that varies, though the drop being
measured is far larger than any of it.

The cost figures cover freight and crude price effects only. They exclude demurrage,
contract penalties, production shut-ins and downstream manufacturing losses, so treat them
as a floor rather than a total.

---

Ebrahim Sharifi
[GitHub](https://github.com/ebiisharifi) ·
[LinkedIn](https://www.linkedin.com/in/ebrahim-sharifi-2147b781/) ·
[Website](https://ebiisharifi.github.io/)
