-- ============================================================================
-- 03 - Did the cargo go somewhere else, or did it just stop?
--
-- Business question: when Hormuz closed, did traffic reroute onto alternative
-- corridors, or did the trade disappear? The answer changes the mitigation
-- strategy completely. Rerouting is a cost and lead-time problem you can plan
-- around. Disappearing volume is a sourcing problem you cannot.
--
-- Method: a difference-in-differences comparison. The control chokepoints are
-- far enough from the Gulf that they show what global shipping did over the
-- same window. If Hormuz falls 90% while the controls are flat, the shock is
-- Hormuz-specific rather than a worldwide slowdown - which is exactly the
-- inference a single-series chart cannot support on its own.
-- ============================================================================


-- ----------------------------------------------------------------------------
-- 3a. Difference-in-differences: focus vs alternative vs control
-- ----------------------------------------------------------------------------
WITH daily AS (
    SELECT
        transit_date,
        chokepoint_name,
        analysis_role,
        period_type,
        SUM(vessel_count) AS vessels
    FROM v_transits
    WHERE analysis_role IN ('focus', 'alternative', 'control')
    GROUP BY transit_date, chokepoint_name, analysis_role, period_type
),
by_group AS (
    SELECT
        analysis_role,
        AVG(CASE WHEN period_type = 'baseline' THEN vessels END) AS baseline_avg,
        AVG(CASE WHEN period_type <> 'baseline' THEN vessels END) AS crisis_avg
    FROM daily
    GROUP BY analysis_role
)
SELECT
    analysis_role,
    ROUND(baseline_avg, 1)                                  AS avg_vessels_baseline,
    ROUND(crisis_avg, 1)                                    AS avg_vessels_since_closure,
    ROUND(crisis_avg - baseline_avg, 1)                     AS absolute_change,
    ROUND(100.0 * (crisis_avg - baseline_avg)
          / baseline_avg, 1)                                AS pct_change,
    -- The diff-in-diff estimate: how much worse each group fared than the
    -- control group over the same period.
    ROUND(
        100.0 * (crisis_avg - baseline_avg) / baseline_avg
        - (SELECT 100.0 * (crisis_avg - baseline_avg) / baseline_avg
           FROM by_group WHERE analysis_role = 'control')
    , 1)                                                    AS excess_pct_vs_control
FROM by_group
ORDER BY CASE analysis_role
             WHEN 'focus' THEN 1 WHEN 'alternative' THEN 2 ELSE 3 END;


-- ----------------------------------------------------------------------------
-- 3b. Same comparison, chokepoint by chokepoint
--
-- Shows which specific alternative corridors absorbed traffic. Cape of Good
-- Hope rising while Hormuz collapses is the signature of rerouting.
-- ----------------------------------------------------------------------------
WITH daily AS (
    SELECT transit_date, chokepoint_name, analysis_role, period_type,
           SUM(vessel_count) AS vessels
    FROM v_transits
    WHERE analysis_role IN ('focus', 'alternative', 'control')
    GROUP BY transit_date, chokepoint_name, analysis_role, period_type
)
SELECT
    chokepoint_name,
    analysis_role,
    ROUND(AVG(CASE WHEN period_type = 'baseline'  THEN vessels END), 1) AS baseline_avg,
    ROUND(AVG(CASE WHEN period_type <> 'baseline' THEN vessels END), 1) AS since_closure_avg,
    ROUND(
        100.0 * (AVG(CASE WHEN period_type <> 'baseline' THEN vessels END)
                 - AVG(CASE WHEN period_type = 'baseline' THEN vessels END))
        / AVG(CASE WHEN period_type = 'baseline' THEN vessels END)
    , 1)                                                                AS pct_change
FROM daily
GROUP BY chokepoint_name, analysis_role
ORDER BY pct_change;


-- ----------------------------------------------------------------------------
-- 3c. Tanker-only view
--
-- Hormuz is an oil chokepoint, so the cleanest substitution signal is in tanker
-- traffic specifically. Container ships were never routing through Hormuz in
-- volume, and including them dilutes the effect.
-- ----------------------------------------------------------------------------
WITH daily AS (
    SELECT transit_date, chokepoint_name, analysis_role, period_type,
           SUM(vessel_count) AS tankers
    FROM v_transits
    WHERE vessel_type_code = 'tanker'
      AND analysis_role IN ('focus', 'alternative', 'control')
    GROUP BY transit_date, chokepoint_name, analysis_role, period_type
)
SELECT
    chokepoint_name,
    analysis_role,
    ROUND(AVG(CASE WHEN period_type = 'baseline'  THEN tankers END), 1) AS baseline_tankers_per_day,
    ROUND(AVG(CASE WHEN period_type <> 'baseline' THEN tankers END), 1) AS crisis_tankers_per_day,
    ROUND(
        AVG(CASE WHEN period_type <> 'baseline' THEN tankers END)
        - AVG(CASE WHEN period_type = 'baseline' THEN tankers END)
    , 1)                                                                AS change_per_day,
    ROUND(
        100.0 * (AVG(CASE WHEN period_type <> 'baseline' THEN tankers END)
                 - AVG(CASE WHEN period_type = 'baseline' THEN tankers END))
        / AVG(CASE WHEN period_type = 'baseline' THEN tankers END)
    , 1)                                                                AS pct_change
FROM daily
GROUP BY chokepoint_name, analysis_role
ORDER BY change_per_day DESC;


-- ----------------------------------------------------------------------------
-- 3d. Absorption check: do the gains on alternative routes cover the losses?
--
-- If alternative corridors gained fewer tanker transits than Hormuz lost, the
-- shortfall is volume that left the seaborne market entirely.
-- ----------------------------------------------------------------------------
WITH daily AS (
    SELECT transit_date, analysis_role, period_type, SUM(vessel_count) AS tankers
    FROM v_transits
    WHERE vessel_type_code = 'tanker'
      AND analysis_role IN ('focus', 'alternative')
    GROUP BY transit_date, analysis_role, period_type
),
change AS (
    SELECT
        analysis_role,
        AVG(CASE WHEN period_type <> 'baseline' THEN tankers END)
        - AVG(CASE WHEN period_type = 'baseline' THEN tankers END) AS daily_change
    FROM daily
    GROUP BY analysis_role
)
SELECT
    ROUND(MAX(CASE WHEN analysis_role = 'focus'       THEN daily_change END), 1) AS hormuz_daily_change,
    ROUND(MAX(CASE WHEN analysis_role = 'alternative' THEN daily_change END), 1) AS alternatives_daily_change,
    ROUND(SUM(daily_change), 1)                                                  AS net_daily_change,
    ROUND(
        100.0 * MAX(CASE WHEN analysis_role = 'alternative' THEN daily_change END)
        / ABS(MAX(CASE WHEN analysis_role = 'focus' THEN daily_change END))
    , 1)                                                                         AS pct_of_loss_absorbed
FROM change;
