-- ============================================================================
-- 05 - What did it cost, and what changed about the cargo?
--
-- Business questions:
--   1. How did the closure move energy prices, and how tightly did prices track
--      the collapse in transits?
--   2. Did the mix of vessels still getting through change? A strait that is
--      "20% open" is a different planning problem depending on whether the 20%
--      is tankers under escort or container ships taking their chances.
-- ============================================================================


-- ----------------------------------------------------------------------------
-- 5a. Energy prices by crisis period
-- ----------------------------------------------------------------------------
WITH priced AS (
    SELECT
        d.full_date,
        p.brent_usd_bbl,
        p.wti_usd_bbl,
        p.henry_hub_usd_mmbtu,
        per.period_name,
        per.period_type,
        per.sort_order
    FROM fact_prices p
    JOIN dim_date d ON d.date_key = p.date_key
    JOIN dim_period per
      ON d.full_date >= per.start_date
     AND (per.end_date IS NULL OR d.full_date <= per.end_date)
    WHERE p.brent_usd_bbl IS NOT NULL
)
SELECT
    period_name,
    COUNT(*)                                              AS trading_days,
    ROUND(AVG(brent_usd_bbl), 2)                          AS avg_brent,
    ROUND(MIN(brent_usd_bbl), 2)                          AS min_brent,
    ROUND(MAX(brent_usd_bbl), 2)                          AS max_brent,
    ROUND(AVG(wti_usd_bbl), 2)                            AS avg_wti,
    ROUND(AVG(henry_hub_usd_mmbtu), 2)                    AS avg_henry_hub,
    ROUND(
        100.0 * (AVG(brent_usd_bbl)
                 - (SELECT AVG(brent_usd_bbl) FROM priced WHERE period_type = 'baseline'))
        / (SELECT AVG(brent_usd_bbl) FROM priced WHERE period_type = 'baseline')
    , 1)                                                  AS brent_pct_vs_baseline
FROM priced
GROUP BY period_name, sort_order
ORDER BY sort_order;


-- ----------------------------------------------------------------------------
-- 5b. Correlation between daily Hormuz transits and the Brent price
--
-- SQLite has no CORR(), so Pearson's r is assembled from its component sums:
--   r = (n*Sxy - Sx*Sy) / sqrt((n*Sxx - Sx^2) * (n*Syy - Sy^2))
--
-- Reported separately for the baseline and the crisis. The relationship is
-- expected to be near zero in normal times - traffic and price simply are not
-- linked day to day - and strongly negative once the strait is the binding
-- constraint on supply.
-- ----------------------------------------------------------------------------
WITH joined AS (
    SELECT
        d.full_date,
        per.period_type,
        SUM(f.vessel_count) AS vessels,
        p.brent_usd_bbl     AS brent
    FROM fact_transits f
    JOIN dim_date  d   ON d.date_key = f.date_key
    JOIN dim_chokepoint c ON c.chokepoint_key = f.chokepoint_key
    JOIN fact_prices p ON p.date_key = f.date_key
    JOIN dim_period per
      ON d.full_date >= per.start_date
     AND (per.end_date IS NULL OR d.full_date <= per.end_date)
    WHERE c.chokepoint_name = 'Strait of Hormuz'
      AND p.brent_usd_bbl IS NOT NULL
    GROUP BY d.full_date, per.period_type, p.brent_usd_bbl
),
stats AS (
    SELECT
        CASE WHEN period_type = 'baseline' THEN 'baseline' ELSE 'since closure' END AS regime,
        COUNT(*)                     AS n,
        SUM(vessels)                 AS sx,
        SUM(brent)                   AS sy,
        SUM(vessels * brent)         AS sxy,
        SUM(vessels * vessels)       AS sxx,
        SUM(brent * brent)           AS syy
    FROM joined
    GROUP BY regime
)
SELECT
    regime,
    n                                                     AS observations,
    ROUND(
        (n * sxy - sx * sy)
        / (SQRT(n * sxx - sx * sx) * SQRT(n * syy - sy * sy))
    , 3)                                                  AS pearson_r,
    ROUND(sx * 1.0 / n, 1)                                AS avg_vessels_per_day,
    ROUND(sy * 1.0 / n, 2)                                AS avg_brent
FROM stats
ORDER BY regime DESC;


-- ----------------------------------------------------------------------------
-- 5c. Vessel mix before and after the closure
--
-- The share columns are what matter here. Absolute counts all fall together;
-- a shift in composition tells you which trades were prioritised.
-- ----------------------------------------------------------------------------
WITH mix AS (
    SELECT
        CASE WHEN period_type = 'baseline' THEN 'baseline' ELSE 'since closure' END AS regime,
        vessel_type_name,
        cargo_category,
        SUM(vessel_count)            AS vessels,
        COUNT(DISTINCT transit_date) AS days
    FROM v_transits
    WHERE chokepoint_name = 'Strait of Hormuz'
    GROUP BY regime, vessel_type_name, cargo_category
),
shares AS (
    SELECT
        regime,
        vessel_type_name,
        cargo_category,
        vessels,
        vessels * 1.0 / days                                    AS per_day,
        100.0 * vessels / SUM(vessels) OVER (PARTITION BY regime) AS pct_of_traffic
    FROM mix
)
SELECT
    vessel_type_name,
    cargo_category,
    ROUND(MAX(CASE WHEN regime = 'baseline'      THEN per_day END), 2) AS baseline_per_day,
    ROUND(MAX(CASE WHEN regime = 'since closure' THEN per_day END), 2) AS crisis_per_day,
    ROUND(MAX(CASE WHEN regime = 'baseline'      THEN pct_of_traffic END), 1) AS baseline_share_pct,
    ROUND(MAX(CASE WHEN regime = 'since closure' THEN pct_of_traffic END), 1) AS crisis_share_pct,
    ROUND(
        MAX(CASE WHEN regime = 'since closure' THEN pct_of_traffic END)
        - MAX(CASE WHEN regime = 'baseline'    THEN pct_of_traffic END)
    , 1)                                                                AS share_shift_pp,
    ROUND(
        100.0 * (MAX(CASE WHEN regime = 'since closure' THEN per_day END)
                 - MAX(CASE WHEN regime = 'baseline'    THEN per_day END))
        / MAX(CASE WHEN regime = 'baseline' THEN per_day END)
    , 1)                                                                AS volume_pct_change
FROM shares
GROUP BY vessel_type_name, cargo_category
ORDER BY baseline_per_day DESC;


-- ----------------------------------------------------------------------------
-- 5d. Brent's biggest single-day moves, matched to events
--
-- Confirms whether the price spikes line up with the dated escalations rather
-- than with unrelated market news.
-- ----------------------------------------------------------------------------
WITH moves AS (
    SELECT
        d.full_date,
        p.brent_usd_bbl,
        p.brent_usd_bbl - LAG(p.brent_usd_bbl) OVER (ORDER BY d.full_date) AS abs_move,
        100.0 * (p.brent_usd_bbl - LAG(p.brent_usd_bbl) OVER (ORDER BY d.full_date))
            / LAG(p.brent_usd_bbl) OVER (ORDER BY d.full_date)             AS pct_move
    FROM fact_prices p
    JOIN dim_date d ON d.date_key = p.date_key
    WHERE p.brent_usd_bbl IS NOT NULL
      AND d.full_date >= '2026-01-01'
)
SELECT
    m.full_date,
    ROUND(m.brent_usd_bbl, 2) AS brent,
    ROUND(m.abs_move, 2)      AS move_usd,
    ROUND(m.pct_move, 2)      AS move_pct,
    e.headline
FROM moves m
LEFT JOIN dim_event e ON e.event_date = m.full_date
ORDER BY ABS(m.pct_move) DESC
LIMIT 15;
