-- ============================================================================
-- 01 - What does normal look like at the Strait of Hormuz?
--
-- Business question: before any disruption, how much traffic moved through the
-- strait, what was it carrying, and how stable was it day to day?
--
-- You cannot size a disruption without a defensible baseline. Everything in the
-- later queries is measured against the numbers this one produces.
-- ============================================================================


-- ----------------------------------------------------------------------------
-- 1a. Baseline daily traffic, with spread
--
-- Standard deviation is computed the long way because SQLite ships no STDDEV.
-- Population form: sqrt(E[x^2] - E[x]^2).
-- ----------------------------------------------------------------------------
WITH daily AS (
    SELECT
        transit_date,
        SUM(vessel_count) AS vessels,
        SUM(cargo_capacity) AS capacity
    FROM v_transits
    WHERE chokepoint_name = 'Strait of Hormuz'
      AND period_type = 'baseline'
    GROUP BY transit_date
)
SELECT
    COUNT(*)                                           AS days_observed,
    MIN(transit_date)                                  AS first_day,
    MAX(transit_date)                                  AS last_day,
    ROUND(AVG(vessels), 1)                             AS avg_vessels_per_day,
    ROUND(
        SQRT(AVG(vessels * vessels) - AVG(vessels) * AVG(vessels))
    , 1)                                               AS stdev_vessels,
    ROUND(
        SQRT(AVG(vessels * vessels) - AVG(vessels) * AVG(vessels))
        / AVG(vessels) * 100
    , 1)                                               AS coefficient_of_variation_pct,
    MIN(vessels)                                       AS quietest_day,
    MAX(vessels)                                       AS busiest_day,
    ROUND(AVG(capacity), 0)                            AS avg_daily_capacity_tons
FROM daily;


-- ----------------------------------------------------------------------------
-- 1b. What is the strait actually carrying? Vessel mix in the baseline period
--
-- Hormuz is an energy chokepoint, so the expectation is that tankers dominate.
-- Quantifying that share is what justifies focusing the cost model on crude.
-- ----------------------------------------------------------------------------
SELECT
    vessel_type_name,
    cargo_category,
    SUM(vessel_count)                                  AS total_vessels,
    ROUND(SUM(vessel_count) * 1.0
          / COUNT(DISTINCT transit_date), 1)           AS avg_per_day,
    ROUND(100.0 * SUM(vessel_count) / SUM(SUM(vessel_count)) OVER ()
    , 1)                                               AS pct_of_traffic
FROM v_transits
WHERE chokepoint_name = 'Strait of Hormuz'
  AND period_type = 'baseline'
GROUP BY vessel_type_name, cargo_category
ORDER BY total_vessels DESC;


-- ----------------------------------------------------------------------------
-- 1c. Is there a seasonal or weekly rhythm worth modelling?
--
-- Ports slow down at weekends; open-water chokepoints usually do not. If the
-- weekend effect here is small, later comparisons can ignore day-of-week
-- without biasing the result.
-- ----------------------------------------------------------------------------
WITH daily AS (
    SELECT transit_date, day_name, is_weekend, SUM(vessel_count) AS vessels
    FROM v_transits
    WHERE chokepoint_name = 'Strait of Hormuz'
      AND period_type = 'baseline'
    GROUP BY transit_date, day_name, is_weekend
)
SELECT
    day_name,
    is_weekend,
    COUNT(*)                                           AS days,
    ROUND(AVG(vessels), 1)                             AS avg_vessels,
    ROUND(100.0 * (AVG(vessels) - (SELECT AVG(vessels) FROM daily))
          / (SELECT AVG(vessels) FROM daily), 1)       AS pct_vs_overall_mean
FROM daily
GROUP BY day_name, is_weekend
ORDER BY avg_vessels DESC;


-- ----------------------------------------------------------------------------
-- 1d. Year-by-year baseline, to check the pre-crisis period was actually stable
--
-- If 2020 looks nothing like 2019 because of the pandemic, a single seven-year
-- average would be misleading and the baseline needs narrowing.
-- ----------------------------------------------------------------------------
WITH daily AS (
    SELECT transit_date, year, SUM(vessel_count) AS vessels
    FROM v_transits
    WHERE chokepoint_name = 'Strait of Hormuz'
    GROUP BY transit_date, year
)
SELECT
    year,
    COUNT(*)                                           AS days,
    ROUND(AVG(vessels), 1)                             AS avg_vessels_per_day,
    ROUND(AVG(vessels)
          - LAG(AVG(vessels)) OVER (ORDER BY year), 1) AS change_vs_prior_year,
    ROUND(100.0 * (AVG(vessels) - LAG(AVG(vessels)) OVER (ORDER BY year))
          / LAG(AVG(vessels)) OVER (ORDER BY year), 1) AS pct_change_vs_prior_year
FROM daily
GROUP BY year
ORDER BY year;
