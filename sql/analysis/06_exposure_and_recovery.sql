-- ============================================================================
-- 06 - Exposure sizing and recovery tracking
--
-- Business questions:
--   1. How many barrels of crude are behind the transits that stopped?
--   2. Is traffic recovering, and at what rate does it get back to normal?
--
-- The barrel conversion is deliberately simple and stated openly: a tanker
-- transit is valued at an average VLCC cargo. Real fleets are a mix of VLCC,
-- Suezmax and Aframax, so this is an order-of-magnitude figure, not a settlement
-- number. It is calibrated against the EIA's published 20.3 million barrels a
-- day in 06b so the size of the error is visible rather than hidden.
-- ============================================================================


-- ----------------------------------------------------------------------------
-- 6a. Tanker transits lost, converted to barrels at risk
-- ----------------------------------------------------------------------------
WITH assumptions AS (
    -- Kept inline so the query runs standalone. Source values live in
    -- data/reference/model_assumptions.csv.
    SELECT 2000000.0 AS vlcc_barrels, 20.3 AS eia_mbd
),
daily AS (
    SELECT transit_date, period_type, SUM(vessel_count) AS tankers
    FROM v_transits
    WHERE chokepoint_name = 'Strait of Hormuz'
      AND vessel_type_code = 'tanker'
    GROUP BY transit_date, period_type
),
rates AS (
    SELECT
        AVG(CASE WHEN period_type = 'baseline'  THEN tankers END) AS baseline_tankers,
        AVG(CASE WHEN period_type <> 'baseline' THEN tankers END) AS crisis_tankers,
        COUNT(CASE WHEN period_type <> 'baseline' THEN 1 END)     AS crisis_days
    FROM daily
)
SELECT
    ROUND(r.baseline_tankers, 1)                                   AS baseline_tankers_per_day,
    ROUND(r.crisis_tankers, 1)                                     AS crisis_tankers_per_day,
    ROUND(r.baseline_tankers - r.crisis_tankers, 1)                AS tankers_lost_per_day,
    r.crisis_days,
    ROUND((r.baseline_tankers - r.crisis_tankers) * r.crisis_days, 0)
                                                                   AS cumulative_tanker_transits_lost,
    ROUND((r.baseline_tankers - r.crisis_tankers)
          * a.vlcc_barrels / 1e6, 1)                               AS million_barrels_per_day_at_risk,
    ROUND((r.baseline_tankers - r.crisis_tankers) * r.crisis_days
          * a.vlcc_barrels / 1e9, 2)                               AS cumulative_billion_barrels_at_risk
FROM rates r CROSS JOIN assumptions a;


-- ----------------------------------------------------------------------------
-- 6b. Calibration check against the EIA's published figure
--
-- If the implied baseline is wildly off 20.3 million b/d, the per-transit
-- barrel assumption needs revisiting before any dollar figure is quoted.
-- ----------------------------------------------------------------------------
WITH assumptions AS (SELECT 2000000.0 AS vlcc_barrels, 20.3 AS eia_mbd),
baseline AS (
    SELECT AVG(tankers) AS tankers_per_day FROM (
        SELECT transit_date, SUM(vessel_count) AS tankers
        FROM v_transits
        WHERE chokepoint_name = 'Strait of Hormuz'
          AND vessel_type_code = 'tanker'
          AND period_type = 'baseline'
        GROUP BY transit_date
    )
)
SELECT
    ROUND(b.tankers_per_day, 1)                                    AS baseline_tankers_per_day,
    ROUND(b.tankers_per_day * a.vlcc_barrels / 1e6, 1)             AS implied_million_bbl_per_day,
    a.eia_mbd                                                      AS eia_published_mbd,
    ROUND(100.0 * (b.tankers_per_day * a.vlcc_barrels / 1e6 - a.eia_mbd)
          / a.eia_mbd, 1)                                          AS pct_difference,
    -- Solve for the cargo size that reproduces the EIA figure exactly.
    ROUND(a.eia_mbd * 1e6 / b.tankers_per_day, 0)                  AS implied_avg_cargo_barrels
FROM baseline b CROSS JOIN assumptions a;


-- ----------------------------------------------------------------------------
-- 6c. Recovery tracking: how close is traffic to normal, month by month?
-- ----------------------------------------------------------------------------
WITH baseline AS (
    SELECT AVG(vessels) AS base FROM (
        SELECT transit_date, SUM(vessel_count) AS vessels
        FROM v_transits
        WHERE chokepoint_name = 'Strait of Hormuz' AND period_type = 'baseline'
        GROUP BY transit_date
    )
),
monthly AS (
    SELECT
        year_month,
        COUNT(DISTINCT transit_date)              AS days,
        SUM(vessel_count) * 1.0
            / COUNT(DISTINCT transit_date)        AS avg_per_day
    FROM v_transits
    WHERE chokepoint_name = 'Strait of Hormuz'
      AND transit_date >= '2026-01-01'
    GROUP BY year_month
)
SELECT
    m.year_month,
    m.days,
    ROUND(m.avg_per_day, 1)                                        AS avg_vessels_per_day,
    ROUND(100.0 * m.avg_per_day / b.base, 1)                       AS pct_of_normal,
    ROUND(100.0 * m.avg_per_day / b.base
          - LAG(100.0 * m.avg_per_day / b.base) OVER (ORDER BY m.year_month)
    , 1)                                                           AS recovery_change_pp
FROM monthly m CROSS JOIN baseline b
ORDER BY m.year_month;


-- ----------------------------------------------------------------------------
-- 6d. Exposure ranking: which chokepoints carry the most concentrated risk?
--
-- Concentration matters as much as volume. A chokepoint carrying a lot of one
-- cargo type has no internal diversification - if it closes, that entire trade
-- stops. This ranks all 28 by traffic and by how one-sided their mix is.
-- ----------------------------------------------------------------------------
WITH by_point AS (
    SELECT
        chokepoint_name,
        analysis_role,
        COUNT(DISTINCT transit_date)                               AS days,
        SUM(vessel_count) * 1.0 / COUNT(DISTINCT transit_date)     AS avg_per_day,
        SUM(CASE WHEN vessel_type_code = 'tanker' THEN vessel_count ELSE 0 END) * 100.0
            / NULLIF(SUM(vessel_count), 0)                         AS tanker_share_pct
    FROM v_transits
    WHERE period_type = 'baseline'
    GROUP BY chokepoint_name, analysis_role
)
SELECT
    chokepoint_name,
    analysis_role,
    ROUND(avg_per_day, 1)                                          AS baseline_vessels_per_day,
    ROUND(tanker_share_pct, 1)                                     AS tanker_share_pct,
    RANK() OVER (ORDER BY avg_per_day DESC)                        AS rank_by_volume,
    RANK() OVER (ORDER BY tanker_share_pct DESC)                   AS rank_by_energy_concentration,
    -- Simple composite: high volume and high tanker concentration together mean
    -- a closure removes a large, undiversifiable slice of energy trade.
    ROUND(avg_per_day * tanker_share_pct / 100.0, 1)               AS energy_exposure_score
FROM by_point
ORDER BY energy_exposure_score DESC;
