-- ============================================================================
-- Strait of Hormuz chokepoint analytics - warehouse schema
--
-- A star schema built for two consumers:
--   1. the SQL analysis in sql/analysis/, and
--   2. Power BI, which reads these tables directly and expects one fact table
--      surrounded by conformed dimensions.
--
-- Grain of fact_transits is one row per date, per chokepoint, per vessel type.
-- PortWatch publishes its data wide (one column per vessel type); unpivoting it
-- here is what lets a single slicer drive every visual in the report instead of
-- needing a separate measure for each vessel class.
--
-- Run with: python src/build_warehouse.py
-- ============================================================================

DROP TABLE IF EXISTS fact_transits;
DROP TABLE IF EXISTS fact_prices;
DROP TABLE IF EXISTS fact_commodity_monthly;
DROP TABLE IF EXISTS dim_event;
DROP TABLE IF EXISTS dim_period;
DROP TABLE IF EXISTS dim_vessel_type;
DROP TABLE IF EXISTS dim_chokepoint;
DROP TABLE IF EXISTS dim_date;

-- ----------------------------------------------------------------------------
-- Dimensions
-- ----------------------------------------------------------------------------

CREATE TABLE dim_date (
    date_key        INTEGER PRIMARY KEY,   -- yyyymmdd, the usual Power BI convention
    full_date       TEXT    NOT NULL UNIQUE,
    year            INTEGER NOT NULL,
    quarter         INTEGER NOT NULL,
    year_quarter    TEXT    NOT NULL,
    month           INTEGER NOT NULL,
    month_name      TEXT    NOT NULL,
    year_month      TEXT    NOT NULL,
    day             INTEGER NOT NULL,
    day_of_week     INTEGER NOT NULL,      -- 0 = Monday
    day_name        TEXT    NOT NULL,
    is_weekend      INTEGER NOT NULL,
    iso_week        INTEGER NOT NULL,
    day_of_year     INTEGER NOT NULL
);

CREATE TABLE dim_chokepoint (
    chokepoint_key  INTEGER PRIMARY KEY,
    portid          TEXT    NOT NULL UNIQUE,
    chokepoint_name TEXT    NOT NULL,
    latitude        REAL,
    longitude       REAL,
    -- Analysis roles. "focus" is Hormuz itself, "alternative" are the routes
    -- cargo diverts onto when Hormuz is shut, "control" are chokepoints far
    -- enough away that they show what normal traffic looked like over the same
    -- period. The control group is what separates a Hormuz-specific shock from
    -- a global shipping slowdown.
    analysis_role   TEXT    NOT NULL DEFAULT 'other'
                    CHECK (analysis_role IN ('focus','alternative','control','other')),
    is_focus        INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE dim_vessel_type (
    vessel_type_key  INTEGER PRIMARY KEY,
    vessel_type_code TEXT NOT NULL UNIQUE,  -- tanker, container, dry_bulk, ...
    vessel_type_name TEXT NOT NULL,
    cargo_category   TEXT NOT NULL,         -- Energy / Containerised / Bulk / Vehicles
    sort_order       INTEGER NOT NULL
);

-- Named windows of the crisis. Every date falls into exactly one, which gives
-- the reports a clean "before vs during" split without hardcoding dates into
-- twenty different queries.
CREATE TABLE dim_period (
    period_key   INTEGER PRIMARY KEY,
    period_name  TEXT NOT NULL,
    period_type  TEXT NOT NULL CHECK (period_type IN ('baseline','crisis','truce')),
    start_date   TEXT NOT NULL,
    end_date     TEXT,                      -- NULL means still running
    description  TEXT,
    sort_order   INTEGER NOT NULL
);

-- Discrete dated events, used to annotate time series charts.
CREATE TABLE dim_event (
    event_key    INTEGER PRIMARY KEY,
    event_date   TEXT    NOT NULL,
    phase        TEXT,
    event_type   TEXT,
    severity     INTEGER CHECK (severity BETWEEN 1 AND 5),
    headline     TEXT    NOT NULL,
    description  TEXT,
    source       TEXT,
    date_key     INTEGER REFERENCES dim_date(date_key)
);

-- ----------------------------------------------------------------------------
-- Facts
-- ----------------------------------------------------------------------------

-- One row per date / chokepoint / vessel type.
CREATE TABLE fact_transits (
    date_key         INTEGER NOT NULL REFERENCES dim_date(date_key),
    chokepoint_key   INTEGER NOT NULL REFERENCES dim_chokepoint(chokepoint_key),
    vessel_type_key  INTEGER NOT NULL REFERENCES dim_vessel_type(vessel_type_key),
    period_key       INTEGER REFERENCES dim_period(period_key),
    vessel_count     INTEGER NOT NULL,
    cargo_capacity   REAL,                  -- PortWatch estimated capacity, metric tons
    PRIMARY KEY (date_key, chokepoint_key, vessel_type_key)
);

CREATE TABLE fact_prices (
    date_key            INTEGER PRIMARY KEY REFERENCES dim_date(date_key),
    brent_usd_bbl       REAL,
    wti_usd_bbl         REAL,
    henry_hub_usd_mmbtu REAL
);

CREATE TABLE fact_commodity_monthly (
    year_month     TEXT NOT NULL,
    commodity      TEXT NOT NULL,
    unit           TEXT,
    price          REAL,
    PRIMARY KEY (year_month, commodity)
);

-- ----------------------------------------------------------------------------
-- Indexes
--
-- fact_transits gets filtered by chokepoint and scanned by date constantly, and
-- the composite primary key only helps when the leading column is date_key. The
-- extra indexes below cover the two access patterns the analysis actually uses.
-- ----------------------------------------------------------------------------

CREATE INDEX idx_transits_chokepoint_date ON fact_transits (chokepoint_key, date_key);
CREATE INDEX idx_transits_vessel_type     ON fact_transits (vessel_type_key);
CREATE INDEX idx_transits_period          ON fact_transits (period_key);
CREATE INDEX idx_date_full                ON dim_date (full_date);
CREATE INDEX idx_date_year_month          ON dim_date (year_month);
CREATE INDEX idx_event_date               ON dim_event (event_date);

-- ----------------------------------------------------------------------------
-- Convenience view: the flat, human-readable join most queries start from.
-- ----------------------------------------------------------------------------

DROP VIEW IF EXISTS v_transits;
CREATE VIEW v_transits AS
SELECT
    d.full_date         AS transit_date,
    d.year,
    d.quarter,
    d.year_quarter,
    d.year_month,
    d.month_name,
    d.day_name,
    d.is_weekend,
    c.chokepoint_name,
    c.portid,
    c.analysis_role,
    c.is_focus,
    v.vessel_type_code,
    v.vessel_type_name,
    v.cargo_category,
    p.period_name,
    p.period_type,
    f.vessel_count,
    f.cargo_capacity
FROM fact_transits f
JOIN dim_date        d ON d.date_key        = f.date_key
JOIN dim_chokepoint  c ON c.chokepoint_key  = f.chokepoint_key
JOIN dim_vessel_type v ON v.vessel_type_key = f.vessel_type_key
LEFT JOIN dim_period p ON p.period_key      = f.period_key;
