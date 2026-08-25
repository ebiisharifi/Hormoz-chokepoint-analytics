"""
Generate the self-contained HTML dashboard.

    python src/build_dashboard.py

Reads the warehouse and outputs/findings.json, and writes dashboard/index.html
with all of its data embedded. No build step, no CDN, no server - open the file
and it works, which is what makes it usable as a portfolio screenshot and as a
GitHub Pages page.

Only aggregates are embedded, never the 390,000-row fact table. The page needs
daily series for eleven chokepoints and a handful of summary tables, which comes
to a few hundred kilobytes once the shared date axis is stored once rather than
repeated per series.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "processed" / "hormuz.db"
OUTPUTS = ROOT / "outputs"
DASHBOARD = ROOT / "dashboard"
DASHBOARD.mkdir(parents=True, exist_ok=True)

FOCUS = "Strait of Hormuz"


def collect() -> dict:
    conn = sqlite3.connect(DB_PATH)

    roles = pd.read_sql_query(
        """SELECT chokepoint_name, analysis_role FROM dim_chokepoint
           WHERE analysis_role <> 'other' ORDER BY chokepoint_name""", conn)

    daily = pd.read_sql_query(
        """
        SELECT transit_date, chokepoint_name,
               SUM(vessel_count) AS vessels,
               SUM(CASE WHEN vessel_type_code='tanker' THEN vessel_count ELSE 0 END) AS tankers
        FROM v_transits
        WHERE analysis_role <> 'other'
        GROUP BY transit_date, chokepoint_name
        ORDER BY transit_date
        """, conn)

    dates = sorted(daily["transit_date"].unique().tolist())
    series = {}
    for name, grp in daily.groupby("chokepoint_name"):
        lookup = grp.set_index("transit_date")
        series[name] = {
            "vessels": [int(lookup["vessels"].get(d, 0)) for d in dates],
            "tankers": [int(lookup["tankers"].get(d, 0)) for d in dates],
        }

    mix = pd.read_sql_query(
        """
        SELECT vessel_type_name,
               CASE WHEN period_type='baseline' THEN 'before' ELSE 'after' END AS regime,
               SUM(vessel_count)*1.0/COUNT(DISTINCT transit_date) AS per_day
        FROM v_transits WHERE chokepoint_name = ?
        GROUP BY vessel_type_name, regime
        """, conn, params=(FOCUS,))

    events = pd.read_sql_query(
        "SELECT event_date, headline, severity, event_type FROM dim_event ORDER BY event_date",
        conn)

    prices = pd.read_sql_query(
        """SELECT d.full_date AS date, p.brent_usd_bbl
           FROM fact_prices p JOIN dim_date d ON d.date_key=p.date_key
           WHERE d.full_date >= '2025-09-01' AND p.brent_usd_bbl IS NOT NULL
           ORDER BY d.full_date""", conn)
    conn.close()

    findings = json.loads((OUTPUTS / "findings.json").read_text(encoding="utf-8"))
    comparison = pd.read_csv(OUTPUTS / "tables" / "chokepoint_comparison.csv")

    return {
        "dates": dates,
        "series": series,
        "roles": dict(zip(roles["chokepoint_name"], roles["analysis_role"])),
        "mix": mix.pivot(index="vessel_type_name", columns="regime",
                         values="per_day").reset_index().to_dict("records"),
        "events": events.to_dict("records"),
        "prices": {"dates": prices["date"].tolist(),
                   "brent": prices["brent_usd_bbl"].round(2).tolist()},
        "comparison": comparison.round(2).to_dict("records"),
        "findings": findings,
    }


TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Strait of Hormuz Supply Chain Risk Dashboard</title>
<style>
:root {
  color-scheme: light;
  --surface-1: #fcfcfb;
  --page: #f4f4f1;
  --text-primary: #0b0b0b;
  --text-secondary: #52514e;
  --muted: #898781;
  --grid: #e1e0d9;
  --axis: #c3c2b7;
  --border: rgba(11,11,11,0.10);
  --s1: #2a78d6;
  --s2: #eb6834;
  --s3: #1baf7a;
  --critical: #d03b3b;
  --good: #0ca30c;
  --warning: #fab219;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    color-scheme: dark;
    --surface-1: #1a1a19;
    --page: #0d0d0d;
    --text-primary: #ffffff;
    --text-secondary: #c3c2b7;
    --muted: #898781;
    --grid: #2c2c2a;
    --axis: #383835;
    --border: rgba(255,255,255,0.10);
    --s1: #3987e5;
    --s2: #d95926;
    --s3: #199e70;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --surface-1: #1a1a19;
  --page: #0d0d0d;
  --text-primary: #ffffff;
  --text-secondary: #c3c2b7;
  --muted: #898781;
  --grid: #2c2c2a;
  --axis: #383835;
  --border: rgba(255,255,255,0.10);
  --s1: #3987e5;
  --s2: #d95926;
  --s3: #199e70;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--page);
  color: var(--text-primary);
  font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
  font-size: 14px;
  line-height: 1.5;
}
.wrap { max-width: 1400px; margin: 0 auto; padding: 28px 24px 64px; }

header.top { margin-bottom: 22px; }
header.top h1 { font-size: 25px; font-weight: 650; margin: 0 0 6px; letter-spacing: -0.01em; }
header.top p { margin: 0; color: var(--text-secondary); max-width: 76ch; }
.meta { margin-top: 10px; font-size: 12.5px; color: var(--muted); }
.meta a { color: var(--s1); text-decoration: none; }
.meta a:hover { text-decoration: underline; }

.filters {
  display: flex; flex-wrap: wrap; gap: 14px; align-items: flex-end;
  background: var(--surface-1); border: 1px solid var(--border);
  border-radius: 10px; padding: 14px 16px; margin-bottom: 18px;
}
.field { display: flex; flex-direction: column; gap: 5px; }
.field label {
  font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em;
  color: var(--muted); font-weight: 600;
}
.field select, .field button {
  font: inherit; font-size: 13px; padding: 7px 11px;
  border: 1px solid var(--border); border-radius: 7px;
  background: var(--page); color: var(--text-primary); cursor: pointer;
}
.seg { display: flex; gap: 0; }
.seg button {
  border-radius: 0; border-right-width: 0;
}
.seg button:first-child { border-radius: 7px 0 0 7px; }
.seg button:last-child { border-radius: 0 7px 7px 0; border-right-width: 1px; }
.seg button[aria-pressed="true"] {
  background: var(--s1); color: #fff; border-color: var(--s1);
}
.spacer { flex: 1 1 auto; }

.kpis {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 14px; margin-bottom: 18px;
}
.kpi {
  background: var(--surface-1); border: 1px solid var(--border);
  border-radius: 10px; padding: 15px 17px;
}
.kpi .label {
  font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em;
  color: var(--muted); font-weight: 600; margin-bottom: 7px;
}
.kpi .value { font-size: 31px; font-weight: 650; letter-spacing: -0.02em; line-height: 1.1; }
.kpi .sub { font-size: 12.5px; color: var(--text-secondary); margin-top: 5px; }
.kpi .value.crit { color: var(--critical); }

.grid { display: grid; gap: 16px; grid-template-columns: 1fr; }
@media (min-width: 1000px) { .grid.two { grid-template-columns: 3fr 2fr; } }

.card {
  background: var(--surface-1); border: 1px solid var(--border);
  border-radius: 10px; padding: 17px 19px 13px; margin-bottom: 16px;
}
.card h2 { font-size: 15.5px; font-weight: 620; margin: 0 0 3px; }
.card .note { font-size: 12.5px; color: var(--text-secondary); margin: 0 0 14px; }
.chart-scroll { overflow-x: auto; }
svg { display: block; max-width: 100%; }
svg text { font-family: inherit; }

.legend { display: flex; flex-wrap: wrap; gap: 16px; margin-top: 10px; font-size: 12.5px; color: var(--text-secondary); }
.legend span { display: inline-flex; align-items: center; gap: 7px; }
.swatch { width: 11px; height: 11px; border-radius: 3px; flex: none; }

table { border-collapse: collapse; width: 100%; font-size: 13px; }
th, td { text-align: right; padding: 7px 11px; border-bottom: 1px solid var(--grid); }
th:first-child, td:first-child { text-align: left; }
th { color: var(--muted); font-weight: 600; font-size: 11.5px;
     text-transform: uppercase; letter-spacing: 0.04em; }
td { font-variant-numeric: tabular-nums; }
tbody tr:hover { background: var(--page); }
.tag { font-size: 11px; padding: 2px 8px; border-radius: 20px; border: 1px solid var(--border); color: var(--text-secondary); }

#tip {
  position: fixed; pointer-events: none; opacity: 0; transition: opacity .1s;
  background: var(--surface-1); border: 1px solid var(--border);
  border-radius: 8px; padding: 9px 12px; font-size: 12.5px;
  box-shadow: 0 6px 24px rgba(0,0,0,.16); z-index: 50; max-width: 260px;
}
#tip .t-date { color: var(--muted); font-size: 11.5px; margin-bottom: 3px; }
#tip .t-val { font-weight: 620; font-size: 15px; }
#tip .t-ev { margin-top: 5px; color: var(--s2); font-size: 12px; }

footer { margin-top: 32px; padding-top: 18px; border-top: 1px solid var(--border);
         font-size: 12.5px; color: var(--muted); }
footer a { color: var(--s1); text-decoration: none; }
</style>
</head>
<body>
<div class="wrap">

<header class="top">
  <h1>Strait of Hormuz Supply Chain Risk Dashboard</h1>
  <p>Roughly a fifth of the world's petroleum liquids moves through this strait. On
     28 February 2026 it closed. This tracks what happened to traffic, how it compares
     with chokepoints elsewhere, and what the disruption costs.</p>
  <div class="meta">
    Daily AIS vessel transits from <a href="https://portwatch.imf.org">IMF PortWatch</a>,
    prices from <a href="https://fred.stlouisfed.org">FRED</a> ·
    data through <strong id="through"></strong>
  </div>
</header>

<div class="filters">
  <div class="field">
    <label for="cp">Chokepoint</label>
    <select id="cp"></select>
  </div>
  <div class="field">
    <label for="metric">Measure</label>
    <select id="metric">
      <option value="vessels">All vessels</option>
      <option value="tankers">Tankers only</option>
    </select>
  </div>
  <div class="field">
    <label>Period</label>
    <div class="seg" id="range">
      <button data-range="all" aria-pressed="true">All</button>
      <button data-range="2y">2 years</button>
      <button data-range="1y">1 year</button>
      <button data-range="crisis">Crisis</button>
    </div>
  </div>
  <div class="spacer"></div>
  <div class="field">
    <label for="theme">Theme</label>
    <button id="theme">Toggle dark</button>
  </div>
</div>

<div class="kpis" id="kpis"></div>

<div class="card">
  <h2 id="heroTitle"></h2>
  <p class="note" id="heroNote"></p>
  <div class="chart-scroll"><svg id="hero" viewBox="0 0 1180 340" role="img"></svg></div>
  <div class="legend">
    <span><i class="swatch" style="background:var(--muted)"></i>Daily</span>
    <span><i class="swatch" style="background:var(--s1)"></i>14-day average</span>
    <span><i class="swatch" style="background:var(--critical)"></i>Pre-crisis normal</span>
  </div>
</div>

<div class="grid two">
  <div class="card">
    <h2>Only Hormuz collapsed</h2>
    <p class="note">Change in daily transits, pre-crisis baseline against the period
       since closure. Control chokepoints sit near zero, which is what shows this was
       specific to Hormuz rather than a global shipping slowdown.</p>
    <div class="chart-scroll"><svg id="cmp" viewBox="0 0 660 430" role="img"></svg></div>
    <div class="legend">
      <span><i class="swatch" style="background:var(--s1)"></i>Strait of Hormuz</span>
      <span><i class="swatch" style="background:var(--s2)"></i>Alternative corridors</span>
      <span><i class="swatch" style="background:var(--muted)"></i>Controls</span>
    </div>
  </div>

  <div class="card">
    <h2>Every class of ship stopped</h2>
    <p class="note">Average vessels per day through Hormuz, before and after
       the closure.</p>
    <div class="chart-scroll"><svg id="mix" viewBox="0 0 460 430" role="img"></svg></div>
    <div class="legend">
      <span><i class="swatch" style="background:var(--s1)"></i>Before closure</span>
      <span><i class="swatch" style="background:var(--s2)"></i>Since closure</span>
    </div>
  </div>
</div>

<div class="card">
  <h2>Crude price response</h2>
  <p class="note">Brent, daily. Marked with the dated escalations from the event log
     below. Shown on its own scale rather than overlaid on the transit series, because sliding
     two different scales together invents a correlation the data has not earned.</p>
  <div class="chart-scroll"><svg id="brent" viewBox="0 0 1180 260" role="img"></svg></div>
</div>

<div class="card">
  <h2>Event log</h2>
  <p class="note">What happened, and when.</p>
  <table>
    <thead><tr><th>Date</th><th style="text-align:left">Event</th><th>Type</th><th>Severity</th></tr></thead>
    <tbody id="events"></tbody>
  </table>
</div>

<div class="card">
  <h2>Chokepoint detail</h2>
  <p class="note">The numbers behind the comparison chart. Every value on this page is
     readable here as text.</p>
  <table>
    <thead><tr>
      <th style="text-align:left">Chokepoint</th><th style="text-align:left">Role</th>
      <th>Baseline /day</th><th>Since closure /day</th><th>Change</th>
    </tr></thead>
    <tbody id="cmpTable"></tbody>
  </table>
</div>

<footer>
  Built by Ebrahim Sharifi · data from IMF PortWatch, FRED and the World Bank ·
  <a href="https://github.com/ebiisharifi">github.com/ebiisharifi</a><br>
  Cost figures are order-of-magnitude estimates built from published shipping economics;
  every input is listed with its source in <code>data/reference/model_assumptions.csv</code>.
</footer>
</div>

<div id="tip"></div>

<script>
const DATA = __DATA__;
const F = DATA.findings;
const tip = document.getElementById('tip');

const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const fmt = (n, d=0) => n.toLocaleString('en-US', {minimumFractionDigits:d, maximumFractionDigits:d});
const el = (tag, attrs={}, text) => {
  const n = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const k in attrs) n.setAttribute(k, attrs[k]);
  if (text !== undefined) n.textContent = text;
  return n;
};

const CLOSURE = '2026-02-28';
const state = { cp: 'Strait of Hormuz', metric: 'vessels', range: 'all' };

/* ---------- setup ---------- */
document.getElementById('through').textContent = F.data_through;

const cpSel = document.getElementById('cp');
Object.keys(DATA.series).sort((a,b) => {
  const rank = n => DATA.roles[n] === 'focus' ? 0 : DATA.roles[n] === 'alternative' ? 1 : 2;
  return rank(a) - rank(b) || a.localeCompare(b);
}).forEach(name => {
  const o = document.createElement('option');
  o.value = name; o.textContent = name;
  if (name === state.cp) o.selected = true;
  cpSel.appendChild(o);
});

/* ---------- KPIs ---------- */
function renderKpis() {
  const i = F.impact, r = F.recovery, p = F.prices, m = F.monte_carlo;
  const cards = [
    ['Traffic now', `${r.latest_30d_pct_of_normal}%`, 'of pre-crisis normal, last 30 days', true],
    ['Drop since closure', `${i.pct_drop_vessels}%`,
     `95% CI ${i.pct_drop_ci_low}% to ${i.pct_drop_ci_high}%`, true],
    ['Transits never made', fmt(i.cumulative_lost_transits),
     `over ${i.crisis_days} days`, false],
    ['Brent', `$${p.brent_crisis_avg}`,
     `${p.brent_pct_increase > 0 ? '+' : ''}${p.brent_pct_increase}% vs pre-crisis`, false],
    ['Exposure at P95', `$${fmt(m.p95_cost_usd_m)}m`,
     `importer taking ${fmt(m.scenario_barrels_per_day)} bbl/day`, false],
  ];
  document.getElementById('kpis').innerHTML = cards.map(([l,v,s,c]) => `
    <div class="kpi"><div class="label">${l}</div>
    <div class="value${c ? ' crit' : ''}">${v}</div>
    <div class="sub">${s}</div></div>`).join('');
}

/* ---------- hero line chart ---------- */
function sliceRange() {
  const d = DATA.dates;
  let from = 0;
  if (state.range === '2y') from = Math.max(0, d.length - 730);
  else if (state.range === '1y') from = Math.max(0, d.length - 365);
  else if (state.range === 'crisis') from = d.findIndex(x => x >= '2026-01-01');
  return from < 0 ? 0 : from;
}

function renderHero() {
  const svg = document.getElementById('hero');
  svg.innerHTML = '';
  const W = 1180, H = 340, L = 56, R = 18, T = 16, B = 34;
  const from = sliceRange();
  const dates = DATA.dates.slice(from);
  const vals = DATA.series[state.cp][state.metric].slice(from);

  const ma = vals.map((_, i) => {
    const s = Math.max(0, i - 13);
    const w = vals.slice(s, i + 1);
    return w.reduce((a,b) => a+b, 0) / w.length;
  });

  const baseIdx = DATA.dates.findIndex(d => d >= CLOSURE);
  const baseVals = DATA.series[state.cp][state.metric].slice(0, baseIdx);
  const baseline = baseVals.reduce((a,b)=>a+b,0) / Math.max(baseVals.length,1);

  const maxV = Math.max(...vals, baseline) * 1.1 || 1;
  const x = i => L + (i / Math.max(dates.length - 1, 1)) * (W - L - R);
  const y = v => T + (1 - v / maxV) * (H - T - B);

  for (let g = 0; g <= 4; g++) {
    const v = maxV * g / 4;
    svg.appendChild(el('line', {x1:L, x2:W-R, y1:y(v), y2:y(v), stroke:css('--grid'), 'stroke-width':1}));
    svg.appendChild(el('text', {x:L-9, y:y(v)+4, 'text-anchor':'end',
      fill:css('--muted'), 'font-size':11}, fmt(v)));
  }

  // crisis shading
  const ci = dates.findIndex(d => d >= CLOSURE);
  if (ci >= 0) {
    svg.appendChild(el('rect', {x:x(ci), y:T, width:(W-R)-x(ci), height:H-T-B,
      fill:css('--critical'), opacity:0.06}));
    svg.appendChild(el('line', {x1:x(ci), x2:x(ci), y1:T, y2:H-B,
      stroke:css('--critical'), 'stroke-width':1.2}));
  }

  svg.appendChild(el('line', {x1:L, x2:W-R, y1:y(baseline), y2:y(baseline),
    stroke:css('--critical'), 'stroke-width':1, opacity:0.55}));
  svg.appendChild(el('text', {x:L+6, y:y(baseline)-7, fill:css('--critical'), 'font-size':11.5},
    `pre-crisis normal ${fmt(baseline,0)}/day`));

  const path = a => a.map((v,i) => `${i?'L':'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join('');
  svg.appendChild(el('path', {d:path(vals), fill:'none', stroke:css('--muted'),
    'stroke-width':0.7, opacity:0.5}));
  svg.appendChild(el('path', {d:path(ma), fill:'none', stroke:css('--s1'),
    'stroke-width':2, 'stroke-linejoin':'round'}));

  // x labels
  const ticks = 6;
  for (let t = 0; t <= ticks; t++) {
    const i = Math.round(t / ticks * (dates.length - 1));
    svg.appendChild(el('text', {x:x(i), y:H-12, 'text-anchor':'middle',
      fill:css('--muted'), 'font-size':11}, dates[i].slice(0, 7)));
  }
  svg.appendChild(el('line', {x1:L, x2:W-R, y1:H-B, y2:H-B, stroke:css('--axis'), 'stroke-width':1}));

  // hover layer
  const hover = el('line', {x1:0, x2:0, y1:T, y2:H-B, stroke:css('--axis'),
    'stroke-width':1, opacity:0});
  svg.appendChild(hover);
  const dot = el('circle', {r:4.5, fill:css('--s1'), stroke:css('--surface-1'),
    'stroke-width':2, opacity:0});
  svg.appendChild(dot);

  const evByDate = {};
  DATA.events.forEach(e => evByDate[e.event_date] = e.headline);

  const capture = el('rect', {x:L, y:T, width:W-L-R, height:H-T-B, fill:'transparent'});
  svg.appendChild(capture);
  capture.addEventListener('mousemove', ev => {
    const box = svg.getBoundingClientRect();
    const px = (ev.clientX - box.left) / box.width * W;
    const i = Math.round((px - L) / (W - L - R) * (dates.length - 1));
    if (i < 0 || i >= dates.length) return;
    hover.setAttribute('x1', x(i)); hover.setAttribute('x2', x(i));
    hover.setAttribute('opacity', 1);
    dot.setAttribute('cx', x(i)); dot.setAttribute('cy', y(vals[i]));
    dot.setAttribute('opacity', 1);
    const evText = evByDate[dates[i]] ? `<div class="t-ev">${evByDate[dates[i]]}</div>` : '';
    tip.innerHTML = `<div class="t-date">${dates[i]}</div>
      <div class="t-val">${fmt(vals[i])} ${state.metric === 'tankers' ? 'tankers' : 'vessels'}</div>
      <div style="color:var(--muted);font-size:11.5px">14-day avg ${fmt(ma[i],1)}</div>${evText}`;
    tip.style.opacity = 1;
    tip.style.left = Math.min(ev.clientX + 16, innerWidth - 280) + 'px';
    tip.style.top = (ev.clientY - 12) + 'px';
  });
  capture.addEventListener('mouseleave', () => {
    tip.style.opacity = 0; hover.setAttribute('opacity', 0); dot.setAttribute('opacity', 0);
  });

  const label = state.metric === 'tankers' ? 'Tanker transits' : 'Vessel transits';
  document.getElementById('heroTitle').textContent = `${label}: ${state.cp}`;
  document.getElementById('heroNote').textContent =
    `Daily counts with a 14-day average. Hover for the value and any event recorded that day.`;
}

/* ---------- comparison bars ---------- */
function renderComparison() {
  const svg = document.getElementById('cmp');
  svg.innerHTML = '';
  const rows = [...DATA.comparison].sort((a,b) => a.pct_change - b.pct_change);
  const W = 660, H = 430, L = 168, R = 54, T = 8, B = 34;
  const min = Math.min(...rows.map(r => r.pct_change), 0);
  const max = Math.max(...rows.map(r => r.pct_change), 0);
  const span = (max - min) || 1;
  const x = v => L + ((v - min) / span) * (W - L - R);
  const bh = (H - T - B) / rows.length;

  const colour = r => r.analysis_role === 'focus' ? css('--s1')
                    : r.analysis_role === 'alternative' ? css('--s2') : css('--muted');

  rows.forEach((r, i) => {
    const cy = T + i * bh;
    const x0 = x(0), x1 = x(r.pct_change);
    const bar = el('rect', {
      x: Math.min(x0, x1), y: cy + bh*0.20, width: Math.abs(x1-x0) || 1,
      height: bh*0.60, fill: colour(r), rx: 3
    });
    svg.appendChild(bar);
    svg.appendChild(el('text', {x:L-10, y:cy+bh/2+4, 'text-anchor':'end',
      fill:css('--text-secondary'), 'font-size':11.5}, r.chokepoint_name));
    svg.appendChild(el('text', {
      x: x1 + (r.pct_change < 0 ? -6 : 6), y: cy+bh/2+4,
      'text-anchor': r.pct_change < 0 ? 'end' : 'start',
      fill: css('--text-secondary'), 'font-size':11
    }, `${r.pct_change > 0 ? '+' : ''}${Math.round(r.pct_change)}%`));

    bar.addEventListener('mousemove', ev => {
      tip.innerHTML = `<div class="t-date">${r.chokepoint_name}</div>
        <div class="t-val">${r.pct_change > 0 ? '+' : ''}${r.pct_change.toFixed(1)}%</div>
        <div style="color:var(--muted);font-size:11.5px">
          ${r.baseline.toFixed(1)} → ${r.crisis.toFixed(1)} vessels/day</div>`;
      tip.style.opacity = 1;
      tip.style.left = Math.min(ev.clientX + 16, innerWidth - 250) + 'px';
      tip.style.top = (ev.clientY - 12) + 'px';
    });
    bar.addEventListener('mouseleave', () => tip.style.opacity = 0);
  });

  svg.appendChild(el('line', {x1:x(0), x2:x(0), y1:T, y2:H-B, stroke:css('--axis'), 'stroke-width':1}));
  svg.appendChild(el('text', {x:(L+W-R)/2, y:H-8, 'text-anchor':'middle',
    fill:css('--muted'), 'font-size':11}, 'Change in daily transits (%)'));
}

/* ---------- vessel mix ---------- */
function renderMix() {
  const svg = document.getElementById('mix');
  svg.innerHTML = '';
  const rows = [...DATA.mix].sort((a,b) => b.before - a.before);
  const W = 460, H = 430, L = 118, R = 52, T = 8, B = 34;
  const max = Math.max(...rows.map(r => r.before)) * 1.12 || 1;
  const x = v => L + (v / max) * (W - L - R);
  const gh = (H - T - B) / rows.length;

  rows.forEach((r, i) => {
    const top = T + i * gh;
    svg.appendChild(el('text', {x:L-10, y:top+gh/2+4, 'text-anchor':'end',
      fill:css('--text-secondary'), 'font-size':11.5}, r.vessel_type_name));

    [['before', css('--s1'), 0], ['after', css('--s2'), 1]].forEach(([k, col, n]) => {
      const bh = gh * 0.30;
      const by = top + gh*0.14 + n * (bh + 2);
      const bar = el('rect', {x:L, y:by, width:Math.max(x(r[k])-L, 1), height:bh,
        fill:col, rx:3});
      svg.appendChild(bar);
      svg.appendChild(el('text', {x:x(r[k])+6, y:by+bh/2+4, fill:css('--text-secondary'),
        'font-size':11}, r[k].toFixed(1)));
      bar.addEventListener('mousemove', ev => {
        tip.innerHTML = `<div class="t-date">${r.vessel_type_name}</div>
          <div class="t-val">${r[k].toFixed(1)}/day</div>
          <div style="color:var(--muted);font-size:11.5px">${k === 'before' ? 'Before closure' : 'Since closure'}</div>`;
        tip.style.opacity = 1;
        tip.style.left = Math.min(ev.clientX + 16, innerWidth - 240) + 'px';
        tip.style.top = (ev.clientY - 12) + 'px';
      });
      bar.addEventListener('mouseleave', () => tip.style.opacity = 0);
    });
  });
  svg.appendChild(el('line', {x1:L, x2:W-R, y1:H-B, y2:H-B, stroke:css('--axis'), 'stroke-width':1}));
  svg.appendChild(el('text', {x:(L+W-R)/2, y:H-8, 'text-anchor':'middle',
    fill:css('--muted'), 'font-size':11}, 'Vessels per day'));
}

/* ---------- brent ---------- */
function renderBrent() {
  const svg = document.getElementById('brent');
  svg.innerHTML = '';
  const W = 1180, H = 260, L = 56, R = 18, T = 16, B = 34;
  const d = DATA.prices.dates, v = DATA.prices.brent;
  const min = Math.min(...v) * 0.94, max = Math.max(...v) * 1.06;
  const x = i => L + (i / Math.max(d.length-1,1)) * (W-L-R);
  const y = p => T + (1 - (p-min)/(max-min)) * (H-T-B);

  for (let g = 0; g <= 4; g++) {
    const p = min + (max-min)*g/4;
    svg.appendChild(el('line', {x1:L, x2:W-R, y1:y(p), y2:y(p), stroke:css('--grid'), 'stroke-width':1}));
    svg.appendChild(el('text', {x:L-9, y:y(p)+4, 'text-anchor':'end',
      fill:css('--muted'), 'font-size':11}, '$' + fmt(p)));
  }

  const ci = d.findIndex(x => x >= CLOSURE);
  if (ci >= 0) {
    svg.appendChild(el('line', {x1:x(ci), x2:x(ci), y1:T, y2:H-B,
      stroke:css('--critical'), 'stroke-width':1.2}));
    svg.appendChild(el('text', {x:x(ci)+6, y:T+13, fill:css('--critical'), 'font-size':11.5},
      'strait closed'));
  }

  svg.appendChild(el('path', {d: v.map((p,i)=>`${i?'L':'M'}${x(i).toFixed(1)},${y(p).toFixed(1)}`).join(''),
    fill:'none', stroke:css('--s2'), 'stroke-width':2, 'stroke-linejoin':'round'}));

  const ticks = 7;
  for (let t = 0; t <= ticks; t++) {
    const i = Math.round(t/ticks*(d.length-1));
    svg.appendChild(el('text', {x:x(i), y:H-12, 'text-anchor':'middle',
      fill:css('--muted'), 'font-size':11}, d[i].slice(0,7)));
  }
  svg.appendChild(el('line', {x1:L, x2:W-R, y1:H-B, y2:H-B, stroke:css('--axis'), 'stroke-width':1}));

  const dot = el('circle', {r:4.5, fill:css('--s2'), stroke:css('--surface-1'),
    'stroke-width':2, opacity:0});
  svg.appendChild(dot);
  const cap = el('rect', {x:L, y:T, width:W-L-R, height:H-T-B, fill:'transparent'});
  svg.appendChild(cap);
  cap.addEventListener('mousemove', ev => {
    const box = svg.getBoundingClientRect();
    const px = (ev.clientX - box.left)/box.width*W;
    const i = Math.round((px-L)/(W-L-R)*(d.length-1));
    if (i < 0 || i >= d.length) return;
    dot.setAttribute('cx', x(i)); dot.setAttribute('cy', y(v[i])); dot.setAttribute('opacity',1);
    tip.innerHTML = `<div class="t-date">${d[i]}</div><div class="t-val">$${v[i].toFixed(2)}</div>
      <div style="color:var(--muted);font-size:11.5px">Brent crude, per barrel</div>`;
    tip.style.opacity = 1;
    tip.style.left = Math.min(ev.clientX+16, innerWidth-240)+'px';
    tip.style.top = (ev.clientY-12)+'px';
  });
  cap.addEventListener('mouseleave', () => { tip.style.opacity = 0; dot.setAttribute('opacity',0); });
}

/* ---------- tables ---------- */
function renderTables() {
  document.getElementById('events').innerHTML = DATA.events.map(e => `
    <tr><td>${e.event_date}</td><td style="text-align:left">${e.headline}</td>
    <td><span class="tag">${e.event_type}</span></td><td>${e.severity}</td></tr>`).join('');

  document.getElementById('cmpTable').innerHTML =
    [...DATA.comparison].sort((a,b) => a.pct_change - b.pct_change).map(r => `
      <tr><td>${r.chokepoint_name}</td><td style="text-align:left">
      <span class="tag">${r.analysis_role}</span></td>
      <td>${r.baseline.toFixed(1)}</td><td>${r.crisis.toFixed(1)}</td>
      <td style="color:${r.pct_change < -20 ? 'var(--critical)' : 'inherit'}">
      ${r.pct_change > 0 ? '+' : ''}${r.pct_change.toFixed(1)}%</td></tr>`).join('');
}

/* ---------- wiring ---------- */
function redrawAll() { renderHero(); renderComparison(); renderMix(); renderBrent(); }

cpSel.addEventListener('change', e => { state.cp = e.target.value; renderHero(); });
document.getElementById('metric').addEventListener('change', e => {
  state.metric = e.target.value; renderHero();
});
document.querySelectorAll('#range button').forEach(b => {
  b.addEventListener('click', () => {
    document.querySelectorAll('#range button').forEach(o => o.setAttribute('aria-pressed', 'false'));
    b.setAttribute('aria-pressed', 'true');
    state.range = b.dataset.range;
    renderHero();
  });
});
document.getElementById('theme').addEventListener('click', () => {
  const dark = document.documentElement.getAttribute('data-theme') === 'dark';
  document.documentElement.setAttribute('data-theme', dark ? 'light' : 'dark');
  redrawAll();
});
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', redrawAll);
addEventListener('resize', () => { renderHero(); });

renderKpis();
renderTables();
redrawAll();
</script>
</body>
</html>
"""


def main() -> int:
    if not DB_PATH.exists() or not (OUTPUTS / "findings.json").exists():
        print("Run src/build_warehouse.py and src/analysis.py first.")
        return 1

    data = collect()
    html = TEMPLATE.replace("__DATA__", json.dumps(data, separators=(",", ":")))

    out = DASHBOARD / "index.html"
    out.write_text(html, encoding="utf-8")
    print(f"{out}  ({out.stat().st_size / 1024:.0f} KB)")
    print(f"  {len(data['series'])} chokepoint series, {len(data['dates'])} days")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
