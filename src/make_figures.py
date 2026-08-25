"""
Charts for the README and the report.

    python src/make_figures.py

Writes PNGs to outputs/figures/.

Design notes, since a portfolio repo should show the reasoning and not just the
output:

  * Colours come from a validated categorical palette, assigned in fixed slot
    order. Slot 1 blue is always the series in focus; controls and context sit
    in muted grey so the eye lands on the point being made.
  * No chart here uses two y-axes. Where transits and the Brent price need to be
    compared, both are indexed to 100 at a common date and plotted on one scale.
    A dual axis lets you slide two unrelated scales against each other until they
    look correlated, which is a claim the data has not earned.
  * Gridlines are solid hairlines one shade off the surface. Dashed grids read as
    thresholds, and there are real thresholds on some of these charts.
  * Labels are selective - the endpoint, the extreme, the annotated event - never
    a number on every point.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import matplotlib
matplotlib.use("Agg")

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.ticker import FuncFormatter

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "processed" / "hormuz.db"
OUTPUTS = ROOT / "outputs"
FIGURES = OUTPUTS / "figures"
FIGURES.mkdir(parents=True, exist_ok=True)

# Palette -------------------------------------------------------------------
SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK_2 = "#52514e"
MUTED = "#898781"
GRID = "#e1e0d9"
AXIS = "#c3c2b7"

S1 = "#2a78d6"   # blue    - the series in focus
S2 = "#eb6834"   # orange
S3 = "#1baf7a"   # aqua
S4 = "#eda100"   # yellow
CRITICAL = "#d03b3b"
GOOD = "#0ca30c"

CLOSURE = pd.Timestamp("2026-02-28")
FOCUS = "Strait of Hormuz"

plt.rcParams.update({
    "figure.facecolor": SURFACE,
    "axes.facecolor": SURFACE,
    "savefig.facecolor": SURFACE,
    "font.family": ["Segoe UI", "DejaVu Sans", "sans-serif"],
    "font.size": 10,
    "axes.edgecolor": AXIS,
    "axes.labelcolor": INK_2,
    "axes.titlecolor": INK,
    "axes.titlesize": 13,
    "axes.titleweight": "600",
    "axes.titlelocation": "left",
    "axes.titlepad": 14,
    "axes.labelsize": 10,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
    "xtick.labelsize": 9,
    "ytick.labelsize": 9,
    "grid.color": GRID,
    "grid.linewidth": 0.7,
    "grid.linestyle": "-",
    "legend.frameon": False,
    "legend.fontsize": 9,
    "figure.dpi": 130,
})


def style(ax, ylabel: str = "", xlabel: str = "") -> None:
    """Recessive chrome: hairline horizontal grid, no top/right spines."""
    ax.grid(True, axis="y", zorder=0)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS)
        ax.spines[side].set_linewidth(0.8)
    if ylabel:
        ax.set_ylabel(ylabel, color=INK_2)
    if xlabel:
        ax.set_xlabel(xlabel, color=INK_2)


def save(fig, name: str) -> None:
    path = FIGURES / name
    fig.savefig(path, bbox_inches="tight", pad_inches=0.3)
    plt.close(fig)
    print(f"  {name}")


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

def load() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict]:
    conn = sqlite3.connect(DB_PATH)
    daily = pd.read_sql_query(
        """
        SELECT transit_date, chokepoint_name, analysis_role, period_type,
               SUM(vessel_count) AS vessels,
               SUM(CASE WHEN vessel_type_code='tanker' THEN vessel_count ELSE 0 END) AS tankers
        FROM v_transits GROUP BY transit_date, chokepoint_name, analysis_role, period_type
        """, conn)
    daily["transit_date"] = pd.to_datetime(daily["transit_date"])

    prices = pd.read_sql_query(
        """SELECT d.full_date AS date, p.brent_usd_bbl
           FROM fact_prices p JOIN dim_date d ON d.date_key=p.date_key
           ORDER BY d.full_date""", conn)
    prices["date"] = pd.to_datetime(prices["date"])

    events = pd.read_sql_query("SELECT * FROM dim_event ORDER BY event_date", conn)
    events["event_date"] = pd.to_datetime(events["event_date"])
    conn.close()

    findings = json.loads((OUTPUTS / "findings.json").read_text(encoding="utf-8"))
    return daily, prices, events, findings


# ---------------------------------------------------------------------------
# Figures
# ---------------------------------------------------------------------------

def fig_hero(daily: pd.DataFrame, events: pd.DataFrame, f: dict) -> None:
    """The whole story in one chart: seven stable years, then a cliff."""
    h = daily[daily["chokepoint_name"] == FOCUS].sort_values("transit_date")
    baseline = f["impact"]["baseline_vessels_per_day"]

    fig, ax = plt.subplots(figsize=(12, 5.2))

    ax.plot(h["transit_date"], h["vessels"], color=MUTED, lw=0.5, alpha=0.45,
            label="Daily transits", zorder=2)
    ax.plot(h["transit_date"], h["vessels"].rolling(14, min_periods=1).mean(),
            color=S1, lw=2, label="14-day average", zorder=3)

    # Fix the scale before placing any annotation - reading get_ylim() while
    # matplotlib is still autoscaling puts labels at coordinates that move.
    top = float(h["vessels"].max()) * 1.12
    ax.set_xlim(h["transit_date"].min(), h["transit_date"].max())
    ax.set_ylim(0, top)

    ax.axhline(baseline, color=AXIS, lw=1, zorder=1)
    # The series is dense here, so the label sits on an opaque patch of the
    # surface colour rather than competing with the grey daily line behind it.
    ax.text(h["transit_date"].min() + pd.Timedelta(days=40), baseline + 2,
            f"Pre-crisis normal: {baseline:.0f} vessels/day",
            color=INK_2, fontsize=9, va="bottom",
            bbox=dict(facecolor=SURFACE, edgecolor="none", pad=1.5))

    ax.axvspan(CLOSURE, h["transit_date"].max(), color=CRITICAL, alpha=0.06, zorder=0)
    ax.axvline(CLOSURE, color=CRITICAL, lw=1.2, zorder=4)
    ax.annotate(
        "28 Feb 2026\nstrait closed",
        xy=(CLOSURE, top * 0.88),
        xytext=(CLOSURE - pd.Timedelta(days=520), top * 0.93),
        color=CRITICAL, fontsize=9.5, ha="right", va="top",
        arrowprops=dict(arrowstyle="->", color=CRITICAL, lw=1.1),
    )

    # Sits in the empty band under the series - daily traffic never dropped
    # below about 14 before 2026, so this strip is clear all the way across.
    latest = h.iloc[-1]
    ax.annotate(
        f"now {f['recovery']['latest_30d_pct_of_normal']:.0f}% of normal",
        xy=(latest["transit_date"], 5),
        xytext=(CLOSURE - pd.Timedelta(days=560), top * 0.095),
        color=CRITICAL, fontsize=9.5, fontweight="600", ha="center", va="center",
        arrowprops=dict(arrowstyle="->", color=CRITICAL, lw=1.1),
    )

    ax.set_title("Seven steady years, then the Strait of Hormuz emptied in a week")
    style(ax, ylabel="Vessels per day")
    ax.xaxis.set_major_locator(mdates.YearLocator())
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    ax.legend(loc="lower left", ncols=2)
    fig.text(0.5, -0.02, "Source: IMF PortWatch daily chokepoint transit calls (AIS)",
             color=MUTED, fontsize=8, ha="center")
    save(fig, "01_hormuz_daily_transits.png")


def fig_event_study(f: dict) -> None:
    """Days since closure, indexed to the pre-crisis average."""
    es = pd.read_csv(OUTPUTS / "tables" / "event_study.csv", parse_dates=["transit_date"])

    fig, ax = plt.subplots(figsize=(10, 4.8))
    ax.plot(es["t"], es["index_vs_baseline"], color=MUTED, lw=0.6, alpha=0.5,
            label="Daily", zorder=2)
    ax.plot(es["t"], 100 * es["ma7"] / f["event_study"]["baseline_mean"],
            color=S1, lw=2.2, label="7-day average", zorder=3)

    ax.axhline(100, color=AXIS, lw=1, zorder=1)
    ax.axvline(0, color=CRITICAL, lw=1.2, zorder=4)
    ax.text(2, 104, "closure", color=CRITICAL, fontsize=9)
    ax.text(-88, 103, "normal = 100", color=INK_2, fontsize=9)

    for pct, label in ((50, "half of normal"), (10, "a tenth of normal")):
        ax.axhline(pct, color=AXIS, lw=0.8, zorder=1)
        ax.text(178, pct + 2, label, color=MUTED, fontsize=8.5, ha="right")

    d50 = f["event_study"]["days_to_50pct"]
    d10 = f["event_study"]["days_to_10pct"]
    if d50 is not None:
        ax.annotate(f"{d50} days", xy=(d50, 50), xytext=(d50 + 22, 68),
                    color=CRITICAL, fontsize=9.5, fontweight="600",
                    arrowprops=dict(arrowstyle="->", color=CRITICAL, lw=1.1))
    if d10 is not None:
        ax.annotate(f"{d10} days", xy=(d10, 10), xytext=(d10 + 22, 27),
                    color=CRITICAL, fontsize=9.5, fontweight="600",
                    arrowprops=dict(arrowstyle="->", color=CRITICAL, lw=1.1))

    ax.set_title("Half the traffic gone in 4 days, ninety percent gone in 7")
    style(ax, ylabel="Traffic, indexed to pre-crisis = 100",
          xlabel="Days from closure (28 February 2026)")
    ax.set_ylim(0, None)
    ax.legend(loc="upper right")
    save(fig, "02_event_study.png")


def fig_chokepoint_comparison(f: dict) -> None:
    """Hormuz against alternative corridors and unrelated control chokepoints."""
    df = pd.read_csv(OUTPUTS / "tables" / "chokepoint_comparison.csv")
    df = df.sort_values("pct_change")

    role_colour = {"focus": S1, "alternative": S2, "control": MUTED}
    colours = df["analysis_role"].map(role_colour)

    fig, ax = plt.subplots(figsize=(10, 6))
    bars = ax.barh(df["chokepoint_name"], df["pct_change"], color=colours,
                   height=0.72, zorder=3)
    ax.axvline(0, color=AXIS, lw=1, zorder=2)

    for bar, value in zip(bars, df["pct_change"]):
        offset = -1.6 if value < 0 else 1.6
        ax.text(value + offset, bar.get_y() + bar.get_height() / 2,
                f"{value:+.0f}%", va="center",
                ha="right" if value < 0 else "left",
                color=INK_2, fontsize=8.5)

    handles = [
        plt.Rectangle((0, 0), 1, 1, color=S1),
        plt.Rectangle((0, 0), 1, 1, color=S2),
        plt.Rectangle((0, 0), 1, 1, color=MUTED),
    ]
    ax.legend(handles, ["Strait of Hormuz", "Alternative corridors", "Control chokepoints"],
              loc="lower right")

    ax.set_title("Only Hormuz collapsed, global shipping carried on")
    style(ax, xlabel="Change in daily transits, baseline vs since closure (%)")
    ax.grid(True, axis="x")
    ax.grid(False, axis="y")
    ax.set_xlim(df["pct_change"].min() * 1.25, max(df["pct_change"].max() * 1.5, 12))
    save(fig, "03_chokepoint_comparison.png")


def fig_indexed_transits_vs_brent(daily: pd.DataFrame, prices: pd.DataFrame) -> None:
    """
    Transits and the Brent price on one axis, both indexed to 100 at 1 Jan 2026.

    Deliberately not a dual-axis chart. Indexing keeps the comparison honest:
    the two lines share a scale, so the gap between them means something.
    """
    start = pd.Timestamp("2026-01-01")
    h = daily[(daily["chokepoint_name"] == FOCUS) & (daily["transit_date"] >= start)]
    h = h.sort_values("transit_date")
    p = prices[(prices["date"] >= start) & prices["brent_usd_bbl"].notna()].sort_values("date")

    t_base = h[h["transit_date"] < CLOSURE]["vessels"].mean()
    p_base = p[p["date"] < CLOSURE]["brent_usd_bbl"].mean()

    fig, ax = plt.subplots(figsize=(11, 4.8))
    ax.plot(h["transit_date"], 100 * h["vessels"].rolling(7, min_periods=1).mean() / t_base,
            color=S1, lw=2.2, label="Hormuz transits (7-day avg)", zorder=3)
    ax.plot(p["date"], 100 * p["brent_usd_bbl"] / p_base,
            color=S2, lw=2.2, label="Brent crude price", zorder=3)

    ax.axhline(100, color=AXIS, lw=1, zorder=1)
    ax.axvline(CLOSURE, color=CRITICAL, lw=1.2, zorder=4)
    ax.text(CLOSURE + pd.Timedelta(days=4), ax.get_ylim()[1] * 0.95,
            "strait closed", color=CRITICAL, fontsize=9, va="top")

    ax.set_title("Traffic fell and crude rose, indexed to January 2026 = 100")
    style(ax, ylabel="Index (Jan 2026 = 100)")
    ax.xaxis.set_major_locator(mdates.MonthLocator())
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b"))
    ax.legend(loc="upper right")
    save(fig, "04_transits_vs_brent_indexed.png")


def fig_vessel_mix(daily: pd.DataFrame) -> None:
    """Which trades kept moving."""
    conn = sqlite3.connect(DB_PATH)
    mix = pd.read_sql_query(
        """
        SELECT vessel_type_name,
               CASE WHEN period_type='baseline' THEN 'baseline' ELSE 'crisis' END AS regime,
               SUM(vessel_count)*1.0/COUNT(DISTINCT transit_date) AS per_day
        FROM v_transits WHERE chokepoint_name = ?
        GROUP BY vessel_type_name, regime
        """, conn, params=(FOCUS,))
    conn.close()

    wide = mix.pivot(index="vessel_type_name", columns="regime", values="per_day")
    wide = wide.sort_values("baseline", ascending=True)

    y = np.arange(len(wide))
    height = 0.38
    fig, ax = plt.subplots(figsize=(9, 4.6))
    ax.barh(y + height / 2 + 0.01, wide["baseline"], height=height,
            color=S1, label="Before closure", zorder=3)
    ax.barh(y - height / 2 - 0.01, wide["crisis"], height=height,
            color=S2, label="Since closure", zorder=3)

    for i, (b, c) in enumerate(zip(wide["baseline"], wide["crisis"])):
        ax.text(b + 0.6, i + height / 2 + 0.01, f"{b:.1f}", va="center",
                color=INK_2, fontsize=8.5)
        ax.text(c + 0.6, i - height / 2 - 0.01, f"{c:.1f}", va="center",
                color=INK_2, fontsize=8.5)

    ax.set_yticks(y, wide.index)
    ax.set_title("Every class of ship stopped, not just tankers")
    style(ax, xlabel="Vessels per day")
    ax.grid(True, axis="x")
    ax.grid(False, axis="y")
    ax.legend(loc="lower right")
    save(fig, "05_vessel_mix.png")


def fig_monte_carlo(f: dict) -> None:
    """Cost exposure as a distribution, with the percentiles a planner would use."""
    mc = f["monte_carlo"]
    sample = pd.read_csv(OUTPUTS / "tables" / "monte_carlo_sample.csv")["total_cost_usd"] / 1e6

    # The right tail runs a long way past P99, so the x-axis is cut there and
    # the overflow folded into the final bin. Without the cut, 99% of the
    # distribution is squeezed into the left fifth of the chart.
    cutoff = mc["p99_cost_usd_m"]
    clipped = sample.clip(upper=cutoff)
    beyond = int((sample > cutoff).sum())

    fig, ax = plt.subplots(figsize=(10, 4.8))
    ax.hist(clipped, bins=70, color=S1, zorder=3)

    top = ax.get_ylim()[1]
    for value, colour, label in (
        (mc["p50_cost_usd_m"], INK_2, "P50"),
        (mc["p90_cost_usd_m"], S2, "P90"),
        (mc["p95_cost_usd_m"], CRITICAL, "P95"),
    ):
        ax.axvline(value, color=colour, lw=1.6, zorder=4)
        ax.text(value, top * 0.97, f" {label}  ${value:,.0f}m",
                color=colour, fontsize=9.5, fontweight="600", va="top")

    ax.set_title(
        f"What a closure costs an importer taking "
        f"{mc['scenario_barrels_per_day']:,} barrels a day"
    )
    style(ax, ylabel="Simulations", xlabel="Total incremental cost (US$ millions)")
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"${v:,.0f}m"))
    ax.set_yticks([])
    ax.set_xlim(0, cutoff * 1.02)
    if beyond:
        ax.text(cutoff, top * 0.55,
                f"  {beyond:,} runs\n  beyond P99",
                color=MUTED, fontsize=8.5, va="center", ha="right")
    fig.text(0.5, -0.03,
             f"{mc['simulations']:,} Monte Carlo runs over closure length, "
             f"crude price uplift and freight uplift",
             color=MUTED, fontsize=8, ha="center")
    save(fig, "06_monte_carlo_exposure.png")


def fig_recovery(f: dict) -> None:
    """Monthly traffic as a share of normal."""
    df = pd.DataFrame(f["recovery"]["monthly"])

    # Colour by whether the month sits before or after the closure, not by how
    # big the bar is. Shading January orange for being "only" 75% of normal
    # would imply a disruption that had not happened yet.
    closure_month = CLOSURE.strftime("%Y-%m")
    is_after = df["year_month"] > closure_month

    fig, ax = plt.subplots(figsize=(9.5, 4.4))
    bars = ax.bar(df["year_month"], df["pct_of_normal"],
                  color=np.where(is_after, CRITICAL, MUTED),
                  width=0.68, zorder=3)
    ax.axhline(100, color=AXIS, lw=1, zorder=2)
    ax.text(len(df) - 0.55, 102, "pre-crisis normal", color=INK_2, fontsize=9,
            ha="right", va="bottom")

    for bar, value in zip(bars, df["pct_of_normal"]):
        ax.text(bar.get_x() + bar.get_width() / 2, value + 2.5,
                f"{value:.0f}%", ha="center", color=INK_2, fontsize=9)

    handles = [plt.Rectangle((0, 0), 1, 1, color=MUTED),
               plt.Rectangle((0, 0), 1, 1, color=CRITICAL)]
    ax.legend(handles, ["Before closure", "After closure"], loc="upper center")

    ax.set_title("Five months on, traffic is still running at a twentieth of normal")
    style(ax, ylabel="Share of pre-crisis normal (%)")
    ax.set_ylim(0, 118)
    plt.setp(ax.get_xticklabels(), rotation=0)
    save(fig, "07_recovery.png")


def main() -> int:
    if not (OUTPUTS / "findings.json").exists():
        print("Run src/analysis.py first.")
        return 1

    daily, prices, events, findings = load()
    print("Writing figures")

    fig_hero(daily, events, findings)
    fig_event_study(findings)
    fig_chokepoint_comparison(findings)
    fig_indexed_transits_vs_brent(daily, prices)
    fig_vessel_mix(daily)
    fig_monte_carlo(findings)
    fig_recovery(findings)

    print(f"\n{len(list(FIGURES.glob('*.png')))} figures in {FIGURES}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
