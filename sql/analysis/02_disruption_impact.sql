-- ============================================================================
-- 02 - How big was the disruption?
--
-- Business question: once the strait closed, how far did traffic fall, how fast,
-- and has any of it come back?
--
-- These are the numbers that go on the front page of the dashboard.
-- ============================================================================


-- ----------------------------------------------------------------------------
-- 2a. Traffic by crisis period, measured against the pre-crisis baseline
-- ----------------------------------------------------------------------------
WITH daily AS (
    SELECT
        v.transit_date,
        v.period_name,
        v.period_type,
        p.sort_order,
        SUM(v.vessel_count)   AS vessels,
        SUM(v.cargo_capacity) AS capacity
    FROM v_transits v
    JOIN dim_period p ON p.period_name = v.period_name
    WHERE v.chokepoint_name = 'Strait of Hormuz'
    GROUP BY v.transit_date, v.period_name, v.period_type, p.sort_order
),
by_period AS (
    SELECT
        period_name,
        period_type,
        sort_order,
        COUNT(*)         AS days,
        AVG(vessels)     AS avg_vessels,
        AVG(capacity)    AS avg_capacity,
        SUM(vessels)     AS total_vessels
    FROM daily
    GROUP BY period_name, period_type, sort_order
),
baseline AS (
    SELECT avg_vessels AS base_vessels, avg_capacity AS base_capacity
    FROM by_period WHERE period_type = 'baseline'
)
SELECT
    b.period_name,
    b.days,
    ROUND(b.avg_vessels, 1)                                    AS avg_vessels_per_day,
    ROUND(b.avg_vessels - base.base_vessels, 1)                AS change_vs_baseline,
    ROUND(100.0 * (b.avg_vessels - base.base_vessels)
          / base.base_vessels, 1)                              AS pct_change_vs_baseline,
    -- Vessels that would have transited on the baseline run-rate but did not.
    ROUND((base.base_vessels - b.avg_vessels) * b.days, 0)     AS cumulative_lost_transits
FROM by_period b
CROSS JOIN baseline base
ORDER BY b.sort_order;


-- ----------------------------------------------------------------------------
-- 2b. How quickly did it collapse? Daily traffic around the closure date
--
-- Indexed to 100 at the pre-crisis average so the drop reads as a percentage
-- rather than a raw count.
-- ----------------------------------------------------------------------------
WITH baseline AS (
    SELECT AVG(vessels) AS base
    FROM (
        SELECT transit_date, SUM(vessel_count) AS vessels
        FROM v_transits
        WHERE chokepoint_name = 'Strait of Hormuz' AND period_type = 'baseline'
        GROUP BY transit_date
    )
),
daily AS (
    SELECT transit_date, SUM(vessel_count) AS vessels
    FROM v_transits
    WHERE chokepoint_name = 'Strait of Hormuz'
      AND transit_date BETWEEN '2026-02-01' AND '2026-04-30'
    GROUP BY transit_date
)
SELECT
    d.transit_date,
    d.vessels,
    ROUND(100.0 * d.vessels / b.base, 1)                       AS index_vs_baseline,
    ROUND(AVG(d.vessels) OVER (
        ORDER BY d.transit_date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
    ), 1)                                                      AS vessels_7day_avg,
    e.headline                                                 AS event_that_day
FROM daily d
CROSS JOIN baseline b
LEFT JOIN dim_event e ON e.event_date = d.transit_date
ORDER BY d.transit_date;


-- ----------------------------------------------------------------------------
-- 2c. Monthly summary for the whole series, with year-on-year comparison
--
-- The YoY column is the one a supply chain director actually asks for: how does
-- this month compare with the same month last year?
-- ----------------------------------------------------------------------------
WITH monthly AS (
    SELECT
        year_month,
        year,
        month_name,
        SUM(vessel_count)                        AS vessels,
        COUNT(DISTINCT transit_date)             AS days,
        ROUND(SUM(vessel_count) * 1.0
              / COUNT(DISTINCT transit_date), 1) AS avg_per_day
    FROM v_transits
    WHERE chokepoint_name = 'Strait of Hormuz'
    GROUP BY year_month, year, month_name
)
SELECT
    year_month,
    days,
    vessels,
    avg_per_day,
    LAG(avg_per_day, 12) OVER (ORDER BY year_month)            AS avg_per_day_last_year,
    ROUND(100.0 * (avg_per_day - LAG(avg_per_day, 12) OVER (ORDER BY year_month))
          / LAG(avg_per_day, 12) OVER (ORDER BY year_month), 1) AS yoy_pct_change
FROM monthly
ORDER BY year_month;


-- ----------------------------------------------------------------------------
-- 2d. Worst sustained stretch: the lowest 30-day window on record
--
-- Useful for the risk register - it answers "how bad has it actually got?"
-- rather than "how bad was one unusual day?"
-- ----------------------------------------------------------------------------
WITH daily AS (
    SELECT transit_date, SUM(vessel_count) AS vessels
    FROM v_transits
    WHERE chokepoint_name = 'Strait of Hormuz'
    GROUP BY transit_date
),
windowed AS (
    SELECT
        transit_date,
        vessels,
        AVG(vessels) OVER (
            ORDER BY transit_date ROWS BETWEEN 29 PRECEDING AND CURRENT ROW
        ) AS avg_30day,
        COUNT(*) OVER (
            ORDER BY transit_date ROWS BETWEEN 29 PRECEDING AND CURRENT ROW
        ) AS window_days
    FROM daily
)
SELECT
    transit_date AS window_ending,
    ROUND(avg_30day, 2) AS avg_vessels_per_day_30d
FROM windowed
WHERE window_days = 30
ORDER BY avg_30day ASC
LIMIT 10;
