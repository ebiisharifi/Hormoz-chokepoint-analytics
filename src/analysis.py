"""
The analysis layer.

    python src/analysis.py

Reads data/processed/hormuz.db, runs every piece of the analysis, and writes:

    outputs/findings.json          every headline number, for the README and dashboard
    outputs/tables/*.csv           result tables, also the Power BI source files
    outputs/figures/*.png          charts

Six things happen here:

  1. Baseline vs disruption, with a bootstrap confidence interval on the drop.
  2. A difference-in-differences check against control chokepoints, to show the
     collapse is specific to Hormuz and not a global shipping slowdown.
  3. An event study around the 28 February 2026 closure.
  4. A rerouting cost model for cargo pushed onto the Cape of Good Hope.
  5. A Monte Carlo simulation of what a closure costs a mid-size importer,
     reported as a loss distribution rather than a single point estimate.
  6. Recovery tracking.

Every published figure this leans on is in data/reference/model_assumptions.csv
with a source link, so the numbers can be checked rather than taken on trust.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "processed" / "hormuz.db"
REFERENCE = ROOT / "data" / "reference"
OUTPUTS = ROOT / "outputs"
TABLES = OUTPUTS / "tables"

TABLES.mkdir(parents=True, exist_ok=True)
(OUTPUTS / "figures").mkdir(parents=True, exist_ok=True)

CLOSURE_DATE = pd.Timestamp("2026-02-28")
FOCUS = "Strait of Hormuz"
SEED = 42


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def load_assumptions() -> dict[str, float]:
    """Published figures used by the cost models, keyed by parameter name."""
    df = pd.read_csv(REFERENCE / "model_assumptions.csv")
    out = {}
    for row in df.itertuples():
        try:
            out[row.parameter] = float(row.value)
        except (TypeError, ValueError):
            out[row.parameter] = row.value
    return out


def load_daily(conn: sqlite3.Connection) -> pd.DataFrame:
    """Daily totals per chokepoint, with role and period attached."""
    df = pd.read_sql_query(
        """
        SELECT transit_date, chokepoint_name, analysis_role, period_name, period_type,
               SUM(vessel_count)   AS vessels,
               SUM(CASE WHEN vessel_type_code = 'tanker' THEN vessel_count ELSE 0 END) AS tankers,
               SUM(cargo_capacity) AS capacity
        FROM v_transits
        GROUP BY transit_date, chokepoint_name, analysis_role, period_name, period_type
        """,
        conn,
    )
    df["transit_date"] = pd.to_datetime(df["transit_date"])
    return df


def load_prices(conn: sqlite3.Connection) -> pd.DataFrame:
    df = pd.read_sql_query(
        """
        SELECT d.full_date AS date, p.brent_usd_bbl, p.wti_usd_bbl, p.henry_hub_usd_mmbtu
        FROM fact_prices p JOIN dim_date d ON d.date_key = p.date_key
        ORDER BY d.full_date
        """,
        conn,
    )
    df["date"] = pd.to_datetime(df["date"])
    return df


# ---------------------------------------------------------------------------
# 1. Baseline vs disruption
# ---------------------------------------------------------------------------

def bootstrap_ci(
    baseline: np.ndarray, crisis: np.ndarray, n_boot: int = 10_000, seed: int = SEED
) -> tuple[float, float]:
    """
    Percentile bootstrap confidence interval on the percentage drop.

    Resampling both periods rather than assuming normality matters here: daily
    transit counts are bounded below at zero and heavily skewed during the
    closure, so a textbook t-interval would put the lower bound below -100%.
    """
    rng = np.random.default_rng(seed)
    b = rng.choice(baseline, size=(n_boot, baseline.size), replace=True).mean(axis=1)
    c = rng.choice(crisis, size=(n_boot, crisis.size), replace=True).mean(axis=1)
    pct = 100.0 * (c - b) / b
    return float(np.percentile(pct, 2.5)), float(np.percentile(pct, 97.5))


def analyse_impact(daily: pd.DataFrame) -> dict:
    h = daily[daily["chokepoint_name"] == FOCUS]
    base = h[h["period_type"] == "baseline"]["vessels"].to_numpy()
    crisis = h[h["period_type"] != "baseline"]["vessels"].to_numpy()

    base_t = h[h["period_type"] == "baseline"]["tankers"].to_numpy()
    crisis_t = h[h["period_type"] != "baseline"]["tankers"].to_numpy()

    lo, hi = bootstrap_ci(base, crisis)
    pct_drop = 100.0 * (crisis.mean() - base.mean()) / base.mean()

    by_period = (
        h.groupby(["period_name", "period_type"], as_index=False)
        .agg(days=("vessels", "size"),
             avg_vessels=("vessels", "mean"),
             avg_tankers=("tankers", "mean"))
    )
    by_period["pct_vs_baseline"] = (
        100.0 * (by_period["avg_vessels"] - base.mean()) / base.mean()
    )
    by_period["lost_transits"] = (
        (base.mean() - by_period["avg_vessels"]) * by_period["days"]
    ).round(0)
    by_period.to_csv(TABLES / "impact_by_period.csv", index=False)

    return {
        "baseline_days": int(base.size),
        "baseline_vessels_per_day": round(float(base.mean()), 1),
        "baseline_tankers_per_day": round(float(base_t.mean()), 1),
        "baseline_stdev": round(float(base.std(ddof=1)), 1),
        "crisis_days": int(crisis.size),
        "crisis_vessels_per_day": round(float(crisis.mean()), 1),
        "crisis_tankers_per_day": round(float(crisis_t.mean()), 1),
        "pct_drop_vessels": round(float(pct_drop), 1),
        "pct_drop_ci_low": round(lo, 1),
        "pct_drop_ci_high": round(hi, 1),
        "pct_drop_tankers": round(
            float(100.0 * (crisis_t.mean() - base_t.mean()) / base_t.mean()), 1
        ),
        "cumulative_lost_transits": int(round((base.mean() - crisis.mean()) * crisis.size)),
        "worst_day_vessels": int(crisis.min()),
        "by_period": by_period.to_dict("records"),
    }


# ---------------------------------------------------------------------------
# 2. Difference-in-differences
# ---------------------------------------------------------------------------

def analyse_diff_in_diff(daily: pd.DataFrame) -> dict:
    """
    Compare the change at Hormuz with the change at unrelated chokepoints.

    Without this, a 90% fall at Hormuz is only evidence that Hormuz fell. The
    control group is what rules out the alternative explanation that all
    shipping fell over the same period.
    """
    subset = daily[daily["analysis_role"].isin(["focus", "alternative", "control"])]
    grouped = (
        subset.assign(regime=np.where(subset["period_type"] == "baseline", "baseline", "crisis"))
        .groupby(["analysis_role", "regime"], as_index=False)["vessels"].mean()
        .pivot(index="analysis_role", columns="regime", values="vessels")
        .reset_index()
    )
    grouped["pct_change"] = 100.0 * (grouped["crisis"] - grouped["baseline"]) / grouped["baseline"]

    control_change = float(grouped.loc[grouped["analysis_role"] == "control", "pct_change"].iloc[0])
    grouped["excess_vs_control"] = grouped["pct_change"] - control_change
    grouped.to_csv(TABLES / "diff_in_diff.csv", index=False)

    per_point = (
        subset.assign(regime=np.where(subset["period_type"] == "baseline", "baseline", "crisis"))
        .groupby(["chokepoint_name", "analysis_role", "regime"], as_index=False)["vessels"].mean()
        .pivot(index=["chokepoint_name", "analysis_role"], columns="regime", values="vessels")
        .reset_index()
    )
    per_point["pct_change"] = (
        100.0 * (per_point["crisis"] - per_point["baseline"]) / per_point["baseline"]
    )
    per_point = per_point.sort_values("pct_change")
    per_point.to_csv(TABLES / "chokepoint_comparison.csv", index=False)

    focus = grouped[grouped["analysis_role"] == "focus"].iloc[0]
    return {
        "hormuz_pct_change": round(float(focus["pct_change"]), 1),
        "control_pct_change": round(control_change, 1),
        "excess_drop_vs_control": round(float(focus["excess_vs_control"]), 1),
        "alternative_pct_change": round(
            float(grouped.loc[grouped["analysis_role"] == "alternative", "pct_change"].iloc[0]), 1
        ),
        "by_role": grouped.to_dict("records"),
        "biggest_faller": per_point.iloc[0]["chokepoint_name"],
        "biggest_riser": per_point.iloc[-1]["chokepoint_name"],
    }


# ---------------------------------------------------------------------------
# 3. Event study
# ---------------------------------------------------------------------------

def analyse_event_study(daily: pd.DataFrame, window: tuple[int, int] = (-90, 180)) -> dict:
    h = daily[daily["chokepoint_name"] == FOCUS].copy()
    h["t"] = (h["transit_date"] - CLOSURE_DATE).dt.days
    h = h[(h["t"] >= window[0]) & (h["t"] <= window[1])].sort_values("t")

    baseline_mean = daily[
        (daily["chokepoint_name"] == FOCUS) & (daily["period_type"] == "baseline")
    ]["vessels"].mean()

    h["index_vs_baseline"] = 100.0 * h["vessels"] / baseline_mean
    h["ma7"] = h["vessels"].rolling(7, min_periods=1).mean()
    h[["transit_date", "t", "vessels", "tankers", "ma7", "index_vs_baseline"]].to_csv(
        TABLES / "event_study.csv", index=False
    )

    # How long from the closure until traffic first fell below 50% and 10%.
    after = h[h["t"] >= 0]
    def first_below(threshold_pct: float) -> int | None:
        hit = after[after["ma7"] < baseline_mean * threshold_pct]
        return int(hit["t"].iloc[0]) if not hit.empty else None

    return {
        "closure_date": CLOSURE_DATE.strftime("%Y-%m-%d"),
        "baseline_mean": round(float(baseline_mean), 1),
        "days_to_50pct": first_below(0.50),
        "days_to_10pct": first_below(0.10),
        "trough_index": round(float(h["index_vs_baseline"].min()), 1),
        "trough_date": h.loc[h["index_vs_baseline"].idxmin(), "transit_date"].strftime("%Y-%m-%d"),
        "latest_index": round(float(h["index_vs_baseline"].iloc[-1]), 1),
        "latest_date": h["transit_date"].iloc[-1].strftime("%Y-%m-%d"),
    }


# ---------------------------------------------------------------------------
# 4. Rerouting cost model
# ---------------------------------------------------------------------------

def analyse_replacement_cost(impact: dict, a: dict) -> dict:
    """
    What it costs to replace the barrels that stopped moving.

    An important distinction that is easy to get wrong, and that changes the
    meaning of every number below.

    Cargo blocked at Hormuz cannot be rerouted. That is what makes a chokepoint
    a chokepoint - the Persian Gulf has no second sea exit, so a tanker loading
    at Ras Tanura or Kharg Island has exactly one way out. Treating the lost
    transits as "voyages that took the long way round" would be wrong, and would
    produce a confident-looking cost figure for something that never happened.

    Two things actually happen instead:

      1. A limited volume escapes overland. The Saudi East-West line to Yanbu
         and the UAE line to Fujairah together bypass the strait, and that is
         the only Gulf crude still reaching the market by sea.
      2. Everything else has to be replaced from somewhere further away -
         Atlantic basin, West Africa, the US Gulf. Those are longer voyages,
         and the published Cape-reroute economics are the right yardstick for
         what the extra sea-miles cost.

    So the figure below is a *replacement sourcing* cost, not a rerouting cost:
    what the market pays in additional freight to cover the same demand from
    more distant suppliers. It is an order-of-magnitude estimate.
    """
    lost_per_day = impact["baseline_tankers_per_day"] - impact["crisis_tankers_per_day"]

    bunker_low = a["cape_detour_extra_bunker_vlcc_low"]
    bunker_high = a["cape_detour_extra_bunker_vlcc_high"]
    bunker_mid = (bunker_low + bunker_high) / 2

    # Pipelines are the only genuine bypass, and they are far too small to cover
    # a 20 million barrel a day flow.
    pipeline_bypass = a["pipeline_bypass_saudi_east_west"] + a["pipeline_bypass_uae_fujairah"]
    baseline_flow = a["hormuz_oil_flow_2024"]
    pipeline_cover_pct = 100.0 * pipeline_bypass / baseline_flow

    # Barrels needing replacement, net of what the pipelines can carry.
    lost_barrels_per_day = lost_per_day * a["vlcc_cargo_capacity"]
    unbypassed_barrels = max(lost_barrels_per_day - pipeline_bypass * 1e6, 0.0)

    voyages_to_replace = unbypassed_barrels / a["vlcc_cargo_capacity"]
    daily_cost = voyages_to_replace * bunker_mid
    extra_days = a["aframax_transit_days_cape"] - a["aframax_transit_days_normal"]

    return {
        "tanker_voyages_lost_per_day": round(float(lost_per_day), 1),
        "pipeline_bypass_mbd": round(pipeline_bypass, 1),
        "pipeline_cover_pct_of_normal_flow": round(pipeline_cover_pct, 1),
        "voyages_needing_replacement_per_day": round(float(voyages_to_replace), 1),
        "extra_freight_cost_per_voyage_usd": int(bunker_mid),
        "daily_replacement_cost_usd_m": round(daily_cost / 1e6, 1),
        "monthly_replacement_cost_usd_m": round(daily_cost * 30 / 1e6, 0),
        "cumulative_replacement_cost_usd_bn": round(
            daily_cost * impact["crisis_days"] / 1e9, 2
        ),
        "extra_transit_days": int(extra_days),
        "transit_time_increase_pct": round(
            100.0 * extra_days / a["aframax_transit_days_normal"], 0
        ),
        "effective_fleet_capacity_loss_pct": round(
            100.0 * (1 - a["annual_round_trips_via_cape"] / a["annual_round_trips_direct"]), 1
        ),
        "extra_insurance_per_vlcc_transit_usd": int(a["vlcc_extra_insurance_cost_per_transit"]),
        "war_risk_premium_multiple": round(
            a["war_risk_premium_peak"] / a["war_risk_premium_pre_crisis"], 1
        ),
    }


# ---------------------------------------------------------------------------
# 5. Monte Carlo
# ---------------------------------------------------------------------------

def monte_carlo_exposure(
    a: dict,
    prices: pd.DataFrame,
    barrels_per_day: float = 50_000,
    n_sims: int = 50_000,
    seed: int = SEED,
) -> dict:
    """
    Cost of a future closure to a mid-size importer taking 50,000 barrels a day.

    A single point estimate is the wrong output for this question - the whole
    risk sits in the tail. Three uncertain inputs are sampled together:

      closure length  lognormal, centred near the ~130 days observed in 2026 but
                      with a long right tail, because closures end for political
                      reasons that do not follow a tidy distribution
      price uplift    triangular, anchored on the actual move from the pre-crisis
                      Brent average to the $126 peak
      freight uplift  triangular, from the published Cape reroute cost range,
                      expressed per barrel over a VLCC cargo

    Reported as P50/P90/P95 so a planner can size a hedge or a buffer against a
    stated confidence level instead of a single average that will always be wrong.
    """
    rng = np.random.default_rng(seed)

    pre = prices[(prices["date"] >= "2025-09-01") & (prices["date"] < "2026-02-28")]
    pre_brent = float(pre["brent_usd_bbl"].mean())

    # Take the peak from the observed FRED series rather than the figure in the
    # assumptions file. Press coverage reported a $126 peak, but that was the
    # March high - the series actually tops out higher in April, and calibrating
    # the simulation to a stale number would understate the tail.
    during = prices[(prices["date"] >= "2026-02-28") & prices["brent_usd_bbl"].notna()]
    peak_brent = float(during["brent_usd_bbl"].max())

    # Lognormal fitted so the median lands at ~130 days.
    duration = rng.lognormal(mean=np.log(130), sigma=0.6, size=n_sims)
    duration = np.clip(duration, 7, 730)

    uplift_peak = peak_brent - pre_brent
    price_uplift = rng.triangular(
        left=0.15 * uplift_peak, mode=0.55 * uplift_peak, right=1.15 * uplift_peak, size=n_sims
    )

    freight_low = a["cape_detour_extra_bunker_vlcc_low"] / a["vlcc_cargo_capacity"]
    freight_high = a["cape_detour_extra_bunker_vlcc_high"] / a["vlcc_cargo_capacity"]
    freight_uplift = rng.triangular(
        left=freight_low, mode=(freight_low + freight_high) / 2, right=freight_high, size=n_sims
    )

    total_cost = barrels_per_day * duration * (price_uplift + freight_uplift)

    # Keep a sample of the actual draws so the chart can histogram real values.
    # Rebuilding a distribution by interpolating stored percentiles invents
    # spikes at the ends that are artefacts of the interpolation, not results.
    rng.shuffle(total_cost)
    pd.DataFrame({"total_cost_usd": total_cost[:20_000]}).to_csv(
        TABLES / "monte_carlo_sample.csv", index=False
    )

    pct = lambda p: float(np.percentile(total_cost, p))
    return {
        "scenario_barrels_per_day": barrels_per_day,
        "simulations": n_sims,
        "pre_crisis_brent": round(pre_brent, 2),
        "peak_brent": peak_brent,
        "median_closure_days": round(float(np.median(duration)), 0),
        "mean_cost_usd_m": round(float(total_cost.mean()) / 1e6, 1),
        "p50_cost_usd_m": round(pct(50) / 1e6, 1),
        "p90_cost_usd_m": round(pct(90) / 1e6, 1),
        "p95_cost_usd_m": round(pct(95) / 1e6, 1),
        "p99_cost_usd_m": round(pct(99) / 1e6, 1),
        "cost_per_barrel_p50": round(pct(50) / (barrels_per_day * np.median(duration)), 2),
        "distribution": np.percentile(total_cost, np.arange(5, 100, 5)).tolist(),
    }


# ---------------------------------------------------------------------------
# 6. Prices and recovery
# ---------------------------------------------------------------------------

def analyse_prices(daily: pd.DataFrame, prices: pd.DataFrame) -> dict:
    h = daily[daily["chokepoint_name"] == FOCUS][["transit_date", "vessels", "period_type"]]
    merged = h.merge(prices, left_on="transit_date", right_on="date", how="inner").dropna(
        subset=["brent_usd_bbl"]
    )

    def r(frame: pd.DataFrame) -> float:
        if len(frame) < 3:
            return float("nan")
        return float(np.corrcoef(frame["vessels"], frame["brent_usd_bbl"])[0, 1])

    def r_diff(frame: pd.DataFrame) -> float:
        """
        Correlation of daily *changes* rather than levels.

        Both series drift over seven years, and correlating two trending series
        mostly measures the shared trend - which is why the baseline correlation
        on levels comes out meaningfully positive when there is no plausible
        day-to-day mechanism linking tanker counts to the oil price. First
        differencing removes the trend and answers the question actually being
        asked: when transits move, does the price move with them?
        """
        d = frame.sort_values("transit_date")[["vessels", "brent_usd_bbl"]].diff().dropna()
        if len(d) < 3:
            return float("nan")
        return float(np.corrcoef(d["vessels"], d["brent_usd_bbl"])[0, 1])

    base = merged[merged["period_type"] == "baseline"]
    crisis = merged[merged["period_type"] != "baseline"]

    pre = prices[(prices["date"] >= "2025-09-01") & (prices["date"] < "2026-02-28")]
    during = prices[prices["date"] >= "2026-02-28"]

    return {
        "corr_baseline": round(r(base), 3),
        "corr_crisis": round(r(crisis), 3),
        "corr_baseline_differenced": round(r_diff(base), 3),
        "corr_crisis_differenced": round(r_diff(crisis), 3),
        "brent_pre_crisis_avg": round(float(pre["brent_usd_bbl"].mean()), 2),
        "brent_crisis_avg": round(float(during["brent_usd_bbl"].mean()), 2),
        "brent_crisis_peak": round(float(during["brent_usd_bbl"].max()), 2),
        "brent_pct_increase": round(
            float(100.0 * (during["brent_usd_bbl"].mean() - pre["brent_usd_bbl"].mean())
                  / pre["brent_usd_bbl"].mean()), 1
        ),
        "brent_peak_pct_increase": round(
            float(100.0 * (during["brent_usd_bbl"].max() - pre["brent_usd_bbl"].mean())
                  / pre["brent_usd_bbl"].mean()), 1
        ),
    }


def analyse_recovery(daily: pd.DataFrame) -> dict:
    h = daily[daily["chokepoint_name"] == FOCUS].copy()
    baseline_mean = h[h["period_type"] == "baseline"]["vessels"].mean()

    recent = h[h["transit_date"] >= "2026-01-01"].copy()
    recent["year_month"] = recent["transit_date"].dt.strftime("%Y-%m")
    monthly = recent.groupby("year_month", as_index=False).agg(
        days=("vessels", "size"), avg_vessels=("vessels", "mean")
    )
    monthly["pct_of_normal"] = 100.0 * monthly["avg_vessels"] / baseline_mean
    monthly.to_csv(TABLES / "recovery_monthly.csv", index=False)

    last30 = h.sort_values("transit_date").tail(30)
    return {
        "latest_30d_avg": round(float(last30["vessels"].mean()), 1),
        "latest_30d_pct_of_normal": round(
            float(100.0 * last30["vessels"].mean() / baseline_mean), 1
        ),
        "monthly": monthly.to_dict("records"),
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    if not DB_PATH.exists():
        print(f"Missing {DB_PATH}. Run src/build_warehouse.py first.")
        return 1

    conn = sqlite3.connect(DB_PATH)
    daily = load_daily(conn)
    prices = load_prices(conn)
    conn.close()

    a = load_assumptions()

    impact = analyse_impact(daily)
    did = analyse_diff_in_diff(daily)
    event = analyse_event_study(daily)
    reroute = analyse_replacement_cost(impact, a)
    mc = monte_carlo_exposure(a, prices)
    price = analyse_prices(daily, prices)
    recovery = analyse_recovery(daily)

    findings = {
        "generated_from": "IMF PortWatch, FRED, World Bank Pink Sheet",
        "data_through": daily["transit_date"].max().strftime("%Y-%m-%d"),
        "impact": impact,
        "diff_in_diff": did,
        "event_study": event,
        "replacement_cost": reroute,
        "monte_carlo": mc,
        "prices": price,
        "recovery": recovery,
    }
    (OUTPUTS / "findings.json").write_text(json.dumps(findings, indent=2), encoding="utf-8")

    # ---- console summary -------------------------------------------------
    line = "=" * 74
    print(line)
    print("STRAIT OF HORMUZ - SUPPLY CHAIN IMPACT ANALYSIS")
    print(f"data through {findings['data_through']}")
    print(line)

    print("\n1. DISRUPTION SIZE")
    print(f"   Baseline traffic          {impact['baseline_vessels_per_day']:>8.1f} vessels/day "
          f"({impact['baseline_days']:,} days)")
    print(f"   Since closure             {impact['crisis_vessels_per_day']:>8.1f} vessels/day "
          f"({impact['crisis_days']:,} days)")
    print(f"   Drop                      {impact['pct_drop_vessels']:>8.1f}%  "
          f"(95% CI {impact['pct_drop_ci_low']:.1f}% to {impact['pct_drop_ci_high']:.1f}%)")
    print(f"   Tanker drop               {impact['pct_drop_tankers']:>8.1f}%")
    print(f"   Transits never made       {impact['cumulative_lost_transits']:>8,}")

    print("\n2. IS IT HORMUZ, OR IS IT EVERYWHERE?")
    print(f"   Hormuz                    {did['hormuz_pct_change']:>8.1f}%")
    print(f"   Alternative corridors     {did['alternative_pct_change']:>8.1f}%")
    print(f"   Control chokepoints       {did['control_pct_change']:>8.1f}%")
    print(f"   Excess drop vs control    {did['excess_drop_vs_control']:>8.1f} pp")

    print("\n3. HOW FAST IT HAPPENED")
    print(f"   Closure                   {event['closure_date']}")
    print(f"   Days to 50% of normal     {event['days_to_50pct']}")
    print(f"   Days to 10% of normal     {event['days_to_10pct']}")
    print(f"   Trough                    {event['trough_index']:.1f}% of normal "
          f"on {event['trough_date']}")

    print("\n4. PRICE RESPONSE")
    print(f"   Brent before              ${price['brent_pre_crisis_avg']:.2f}")
    print(f"   Brent during (avg)        ${price['brent_crisis_avg']:.2f}  "
          f"({price['brent_pct_increase']:+.1f}%)")
    print(f"   Brent peak                ${price['brent_crisis_peak']:.2f}  "
          f"({price['brent_peak_pct_increase']:+.1f}%)")
    print(f"   Correlation (levels)       baseline {price['corr_baseline']:+.3f}, "
          f"crisis {price['corr_crisis']:+.3f}")
    print(f"   Correlation (daily change) baseline {price['corr_baseline_differenced']:+.3f}, "
          f"crisis {price['corr_crisis_differenced']:+.3f}")

    print("\n5. REPLACEMENT SOURCING COST")
    print(f"   Tanker voyages lost/day   {reroute['tanker_voyages_lost_per_day']:>8.1f}")
    print(f"   Pipeline bypass           {reroute['pipeline_bypass_mbd']:>8.1f} mb/d "
          f"({reroute['pipeline_cover_pct_of_normal_flow']:.0f}% of normal flow)")
    print(f"   Voyages to replace/day    {reroute['voyages_needing_replacement_per_day']:>8.1f}")
    print(f"   Extra freight per voyage  ${reroute['extra_freight_cost_per_voyage_usd']:>7,}")
    print(f"   Cost per day              ${reroute['daily_replacement_cost_usd_m']:>7.1f}m")
    print(f"   Cumulative                ${reroute['cumulative_replacement_cost_usd_bn']:>7.2f}bn")
    print(f"   Transit time              +{reroute['extra_transit_days']} days "
          f"({reroute['transit_time_increase_pct']:.0f}% longer)")
    print(f"   War risk premium          {reroute['war_risk_premium_multiple']:.1f}x pre-crisis")

    print(f"\n6. FORWARD RISK - importer taking {mc['scenario_barrels_per_day']:,} bbl/day")
    print(f"   Median loss (P50)         ${mc['p50_cost_usd_m']:>7.1f}m")
    print(f"   P90                       ${mc['p90_cost_usd_m']:>7.1f}m")
    print(f"   P95                       ${mc['p95_cost_usd_m']:>7.1f}m")
    print(f"   P99                       ${mc['p99_cost_usd_m']:>7.1f}m")

    print("\n7. RECOVERY")
    print(f"   Last 30 days              {recovery['latest_30d_avg']:.1f} vessels/day "
          f"({recovery['latest_30d_pct_of_normal']:.1f}% of normal)")

    print("\n" + line)
    print(f"findings.json and {len(list(TABLES.glob('*.csv')))} tables written to outputs/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
