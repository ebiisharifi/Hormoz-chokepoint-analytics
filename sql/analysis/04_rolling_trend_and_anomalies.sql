-- ============================================================================
-- 04 - Rolling trends, volatility and early warning
--
-- Business question: could this have been seen coming, and what would a
-- monitoring rule look like that flags a chokepoint before it fully closes?
--
-- A dashboard that only reports what already happened is a report. A dashboard
-- with a threshold on it is a control. These queries build the threshold.
-- ============================================================================


-- ----------------------------------------------------------------------------
-- 4a. Rolling averages and volatility on the full Hormuz series
--
-- 7-day smooths out the day-to-day noise, 30-day gives the trend, and the
-- rolling standard deviation is what turns a level into a control limit.
-- ----------------------------------------------------------------------------
WITH daily AS (
    SELECT transit_date, SUM(vessel_count) AS vessels
    FROM v_transits
    WHERE chokepoint_name = 'Strait of Hormuz'
    GROUP BY transit_date
)
SELECT
    transit_date,
    vessels,
    ROUND(AVG(vessels) OVER w7,  1)  AS ma_7day,
    ROUND(AVG(vessels) OVER w30, 1)  AS ma_30day,
    ROUND(
        SQRT(
            AVG(vessels * vessels) OVER w30
            - AVG(vessels) OVER w30 * AVG(vessels) OVER w30
        )
    , 2)                             AS rolling_stdev_30day,
    ROUND(vessels - LAG(vessels, 1) OVER (ORDER BY transit_date), 0) AS day_over_day,
    ROUND(vessels - LAG(vessels, 7) OVER (ORDER BY transit_date), 0) AS week_over_week
FROM daily
WINDOW
    w7  AS (ORDER BY transit_date ROWS BETWEEN  6 PRECEDING AND CURRENT ROW),
    w30 AS (ORDER BY transit_date ROWS BETWEEN 29 PRECEDING AND CURRENT ROW)
ORDER BY transit_date;


-- ----------------------------------------------------------------------------
-- 4b. Control chart: days where traffic broke out of its normal band
--
-- The band is set from the pre-crisis period only. Using the full series would
-- let the crisis inflate its own control limits and hide the very signal the
-- chart exists to catch.
-- ----------------------------------------------------------------------------
WITH daily AS (
    SELECT transit_date, period_type, SUM(vessel_count) AS vessels
    FROM v_transits
    WHERE chokepoint_name = 'Strait of Hormuz'
    GROUP BY transit_date, period_type
),
limits AS (
    SELECT
        AVG(vessels) AS mu,
        SQRT(AVG(vessels * vessels) - AVG(vessels) * AVG(vessels)) AS sigma
    FROM daily
    WHERE period_type = 'baseline'
)
SELECT
    d.transit_date,
    d.vessels,
    ROUND(l.mu, 1)                                     AS baseline_mean,
    ROUND((d.vessels - l.mu) / l.sigma, 2)             AS z_score,
    CASE
        WHEN (d.vessels - l.mu) / l.sigma <= -3 THEN 'severe (3+ sigma below)'
        WHEN (d.vessels - l.mu) / l.sigma <= -2 THEN 'warning (2 sigma below)'
        WHEN (d.vessels - l.mu) / l.sigma >=  3 THEN 'unusually high'
        ELSE 'normal'
    END                                                AS signal
FROM daily d
CROSS JOIN limits l
WHERE ABS((d.vessels - l.mu) / l.sigma) >= 2
ORDER BY d.transit_date;


-- ----------------------------------------------------------------------------
-- 4c. First breach: when would a 2-sigma rule have fired?
--
-- Compared against the 28 February strike date, this is the lead time the rule
-- would have bought a planning team.
-- ----------------------------------------------------------------------------
WITH daily AS (
    SELECT transit_date, period_type, SUM(vessel_count) AS vessels
    FROM v_transits
    WHERE chokepoint_name = 'Strait of Hormuz'
    GROUP BY transit_date, period_type
),
limits AS (
    SELECT AVG(vessels) AS mu,
           SQRT(AVG(vessels * vessels) - AVG(vessels) * AVG(vessels)) AS sigma
    FROM daily WHERE period_type = 'baseline'
),
breaches AS (
    SELECT d.transit_date, d.vessels, (d.vessels - l.mu) / l.sigma AS z
    FROM daily d CROSS JOIN limits l
    WHERE d.transit_date >= '2026-01-01'
      AND (d.vessels - l.mu) / l.sigma <= -2
)
SELECT
    MIN(transit_date)                                  AS first_2sigma_breach,
    (SELECT MIN(transit_date) FROM breaches WHERE z <= -3) AS first_3sigma_breach,
    (SELECT event_date FROM dim_event ORDER BY event_date LIMIT 1) AS first_recorded_event,
    JULIANDAY((SELECT event_date FROM dim_event ORDER BY event_date LIMIT 1))
        - JULIANDAY(MIN(transit_date))                 AS days_of_early_warning
FROM breaches;


-- ----------------------------------------------------------------------------
-- 4d. Streak analysis: longest run of consecutive days below half of normal
--
-- Uses the classic gaps-and-islands trick - subtract a dense row number from
-- the date, and consecutive days collapse to a constant group key.
-- ----------------------------------------------------------------------------
WITH daily AS (
    SELECT transit_date, period_type, SUM(vessel_count) AS vessels
    FROM v_transits
    WHERE chokepoint_name = 'Strait of Hormuz'
    GROUP BY transit_date, period_type
),
threshold AS (
    SELECT AVG(vessels) * 0.5 AS half_normal
    FROM daily WHERE period_type = 'baseline'
),
flagged AS (
    SELECT
        d.transit_date,
        d.vessels,
        CASE WHEN d.vessels < t.half_normal THEN 1 ELSE 0 END AS is_low
    FROM daily d CROSS JOIN threshold t
),
grouped AS (
    SELECT
        transit_date,
        vessels,
        is_low,
        JULIANDAY(transit_date)
            - ROW_NUMBER() OVER (PARTITION BY is_low ORDER BY transit_date) AS streak_id
    FROM flagged
)
SELECT
    MIN(transit_date)                          AS streak_start,
    MAX(transit_date)                          AS streak_end,
    COUNT(*)                                   AS consecutive_days,
    ROUND(AVG(vessels), 1)                     AS avg_vessels_during_streak
FROM grouped
WHERE is_low = 1
GROUP BY streak_id
ORDER BY consecutive_days DESC
LIMIT 10;
