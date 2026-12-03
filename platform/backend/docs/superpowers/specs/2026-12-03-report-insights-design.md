# Insight-first reports — design

Date: 2026-12-03. Status: draft for approval.
Builds on `2026-12-03-filtered-themed-reports-design.md` (filters, designs,
Chrome printing, S3: unchanged).

## Why

A report is read by people who will not open the Dashboard. Today's PDF
mostly shows charts and leaves the reader to find the story: at most five
findings in total (the Dashboard's top five, two per indicator), most cards
get no sentence, and the Evidence pages are charts about one indicator. The
user (2026-12-03): "a report means insights already, rather than finding them
out". Charts stay where they help, but text leads.

The place × indicator heatmap printed badly (screenshot, survey 102):
"null" in empty cells, columns named by raw feed ids (`6abcd621571f…`), 12
columns of large numbers that don't fit A4.

## Goals

1. **Overall insights**: 3–6 sentences computed across several indicators
   (who is behind on many, what moves together, how many indicators improved,
   where the place is ahead of / behind its parent, the consistent best place).
2. **Where to focus**: a ranked short list of places (up to 5) and of
   indicators (up to 3) that need attention, each with one plain sentence of
   why.
3. **Indicator by indicator**: for each reported indicator, its value and
   2–3 insight sentences (level against the parent, change, spread best↔worst,
   what stands out, concentration, people affected, data caveat, projection).
4. **Looking ahead**: simple trend projections where a figure has enough
   history, clearly labelled as projections with a likely range; none where
   the data can't support one.
5. Fewer, better charts: a map and a ranking for the main indicator, a small
   trend line per indicator only when it has history, one projection chart;
   no place × indicator heatmaps in the PDF. The heatmap's "null" text is
   fixed at the source (it also shows on the Dashboard).

## Non-goals

- Targets or goals per indicator (user: none for now). Focus is judged by
  comparing places with each other and with their own past. A target field
  can come later and plug into Where to focus.
- AI-written text. Every sentence is a fixed template filled by code (user
  left the choice to the author; author's pick A). An AI one-line summary on
  top can be added later; every insight carries `numbers` so the existing
  number guard could check it.
- Changing the Dashboard screen. The new block is available from `/view` only
  when asked for; the portal doesn't get it by default.

## Anti-goals

- No number that the dashboard calculation didn't produce; projections are
  computed by code from the same per-period values the trend uses.
- No projection from fewer than 3 periods, from a running total with no period
  of its own, or across overlapping periods (HMIS year-to-date slices).
- No insight about a flagged value (over 100%, negative): same rule as
  findings (`trust.rankable`).
- Never present a projection or an association as a fact: projections say
  "at the current pace … would", associations say "not cause".

## Approaches considered

- **A. Fixed rules (picked).** Template sentences filled from computed values;
  traceable, identical every run, free. Reads a little mechanical.
- B. AI writes from the computed facts, number guard checks, fallback to A.
  Reads better; varies run to run, costs per report, fails when the Bedrock
  key expires. Left for later as an optional summary.

Where the logic lives:
- **Inside the dashboard module (picked)**: a new `dashboard/insights.py`
  working on the same `Candidate` list `view()` builds, returned as an opt-in
  `insights` section of `view()`. One calculation; the Dashboard can show it
  later without a second implementation.
- A report-only module re-deriving candidates: duplicates `_State` logic and
  can drift from the screen. Rejected.

## Design

### The `insights` section of `view()`

`dashboard.service.view(db, sid, flt, sections=[...])` accepts a new section
name `"insights"`, computed only when asked (it is **not** in the default
section list, so `/view` answers stay as they are). The report job asks for
all default sections plus `"insights"`.

**Which indicators** (author's call, so the PDF never disagrees with the
Dashboard): Overall insights and Where to focus run on the **same candidate
list `view()` already builds** (`_candidate_figures`, up to 40), so every
"N of M" matches the Dashboard's findings. The **indicator blocks** cover the
first **12** of that list (cards first, then the chosen indicator, then the
rest in the existing order). Asking for `"insights"` changes nothing in the
other sections: findings, cards, act and explore are identical with and
without it. Figures whose label is an unreadable id (12+ hex characters, or
`field_…`/UUID patterns) are left out of insights and counted in a note:
"N figures have no readable name yet; rename them in Website tables."

Response shape (all sentences carry `numbers` like findings: `[{text, value, of}]`):

```json
"insights": {
  "overall":   [{"type": "behind_on_many", "sentence": "…", "numbers": [...], "figures": [...]}],
  "focus": {
    "places":     [{"place": "East Garo Hills", "score": 0.81, "sentence": "…", "numbers": [...],
                    "behind": 5, "of": 12, "worse": 3, "filter": {...}}],
    "indicators": [{"figure": "KPI-10", "sentence": "…", "numbers": [...]}]
  },
  "indicators": [{"figure": "KPI-10", "label": "…", "value_text": "82.8%",
                  "insights": [{"type": "level", "sentence": "…", "numbers": [...]}],
                  "trend": [{"label": "2018-2019", "value": 78.8}, …],
                  "projection": {...} | null}],
  "projections": [{"figure": "KPI-10", "sentence": "…", "numbers": [...],
                   "points": [...], "projected": [...], "low": [...], "high": [...]}],
  "notes": ["…"]
}
```

### Overall insights (`overall`, 3–6, best first)

Each rule is skipped when its data is missing; ranked by the findings'
score idea (size × reach × reliability), at most 6:

1. **Behind on many** (existing `findings.behind_on_many`, sentence reused).
2. **Best on many** (new, mirror): places in the top fifth on ≥3 indicators.
3. **Moves together** (existing `moves_together`, at most 2 pairs).
4. **Momentum** (new): "Of 9 indicators with an earlier value, 6 improved and
   3 got worse since 2018-2019; the biggest improvement was X (+4.0 pts), the
   biggest slip Y (−2.1 pts)." Needs ≥3 directed indicators with a previous
   value; neutral indicators are counted as changed, not as better/worse.
5. **Against the parent** (new, state or district scope only): "Bihar is ahead
   of India on 4 of 7 indicators and behind on 3; furthest behind on
   Literacy Rate (−15.9 pts)." Uses `values.parent` (state scope) / the state
   (district scope); rates with a direction only.
6. **Data coverage** (new, only when it matters): "3 of 12 indicators have
   values for fewer than half the districts."

### Where to focus (`focus`)

**Places** (up to 5, at the scope's sub-level: states for All India, districts
for a state; needs ≥3 directed indicators with ≥5 places each). **For a
district report** (author's call) the list is replaced by one sentence about
the district itself among its state's districts: "Patna is in the bottom
fifth of Bihar's districts on 2 of 9 indicators and got worse on 1 since …";
Best on many, Data coverage, spread and rank sentences likewise describe the
district's position among its state's districts.
- per place: `behind` = indicators where it is in the bottom fifth
  (`rules.percentile_scores`), `worse` = indicators where it got worse beyond
  the findings' change threshold (`_big_enough`), `shortfall` = its share of
  people affected summed over indicators that have a base (existing
  `_shortfall`).
- score = 0.5 × behind/indicators + 0.3 × worse/indicators-with-previous +
  0.2 × shortfall share (weights builder may tune; documented in code).
- kept when score ≥ 0.2 and behind ≥ 2 (or worse ≥ 2).
- sentence: "East Garo Hills: in the bottom fifth on 5 of 12 indicators and
  worse on 3 since 2018-2019; furthest behind on ANC 1st trimester (54.1%
  against 71.0% for Meghalaya)." Parts left out when empty.

**Indicators** (up to 3): directed indicators where the scope is furthest
behind its parent (relative gap) or that worsened most, one sentence each
("Literacy Rate: 15.9 pts behind India and the lowest of the 6 states shown"
… only facts the values give).

### Indicator by indicator (`indicators`)

For each reported indicator, candidate sentences from this menu, each with a
score; the top **3** are kept (at least the level sentence when there is a
value):

| type | when | example |
|---|---|---|
| `level` | always with a value | "82.8% in Bihar, 3.1 pts above India." (parent only when known; rank among siblings when the parent's places exist: "8th of 36 states") |
| `change` | previous value exists, directed | "Up 4.0 pts since 2018-2019 (78.8%)." neutral: "Up 17.8% since …" with no good/bad word |
| `spread` | ≥5 places, rate | "Ranges from 69.0% in Gaya to 85.0% in Darbhanga, a 16.0-pt gap." counts: share of the top place |
| existing detectors for this figure | as in findings | stands out, concentration, people affected, data warning, turning point (their sentences reused) |
| `projection` | see below | "At the current pace it would reach 86.9% in 2020-2021." |

`trend` = the figure's distinct-period values (`_sparks_and_trends`), used
for a small line in the PDF only when it has ≥3 points.

### Looking ahead (`projections`)

- **Only when the chosen period is the survey's latest distinct period**
  (latest full year, or latest year-only slice). For an older period, or a
  year-to-date slice, no projection is printed and the Looking ahead page
  says "Projections are shown for the latest full period only" (author's
  call: a projection for a year whose real value is already in the survey, or
  partly visible, would read wrong).
- Input: the figure's distinct non-overlapping periods (`rules.distinct_slices`:
  full years or year-only slices), last up to 6 points, ≥3 required.
- Ordinary least squares on period index; projected 1 and 2 periods ahead.
- Likely range = projection ± 1.645 × residual standard error × the standard
  prediction factor (90% interval); for `%` units clamped to 0–100, counts
  clamped at 0.
- Skipped when R² < 0.5 (sentence instead: none; the indicator just gets no
  projection) or for undated / running-total figures.
- Sentence: "At the current pace (+2.0 pts a year), Institutional Delivery Rate
  would reach 86.9% in 2020-2021 (likely 84.1%–89.7%)." When direction says
  the trend is bad: "… would fall to …". Labelled "Projection" in the PDF,
  with a footnote: "Straight-line trend of the last N periods; not a forecast
  model; real values depend on what changes."
- Up to 4 projections listed, best evidence first (R² × points); the main
  indicator's gets a chart (actual line + dashed projection + range band).

### PDF (report.html)

New page order:

1. Cover (unchanged).
2. **At a Glance**: cards (unchanged) + "The story in brief": the top 3
   overall insights as numbered statements (replaces the single quote).
3. **Overall insights**: all overall sentences, then **Where to focus**:
   places as a short table (place · behind on · worse on · why) and the focus
   indicators as bullets. No chart.
4. **Indicator by indicator**: one block per indicator: name, value (big),
   2–3 sentences, a small trend line on the right only when it has ≥3 points.
   Two blocks per row where they fit; blocks never split across pages.
5. **Looking ahead** (only when there is at least one projection): sentences +
   the main indicator's projection chart + the footnote.
6. **Evidence in brief** (slimmer, a fixed list): the main indicator's map,
   its ranking and the full table only (explore panels of type `map`,
   `ranking`, `table`). Every other explore panel, both "Where to act" panels
   and the per-finding proof charts are not printed (still on the Dashboard);
   their facts are in the sentences (people affected → indicator blocks and
   Where to focus).
7. Notes & Sources (+ the unnamed-figures note), back cover (unchanged).

Key Findings as a separate page goes: its sentences are in Overall / the
indicator blocks.

### Heatmap fix (Dashboard too)

`charts/heatmap._rows`: a missing cell is sent with `text: ""` (and a tip
"no value"), so data labels show nothing instead of "null". Applies to all
three heatmaps.

### Module and files

- `app/modules/dashboard/insights.py` (new): `build(st, cands, sv, trends) -> dict`
  plus the rule functions; uses `findings` helpers (`_Text`, thresholds,
  `behind_on_many`, `moves_together`, per-figure detectors).
- `app/modules/dashboard/projection.py` (new): `project(points, unit,
  direction) -> Projection | None` (pure, unit-tested).
- `dashboard/service.py`: `"insights"` opt-in section; widened candidates when
  it is asked.
- `dashboard_report/templates/report.html`, `base.css`, `report.js`: new pages;
  `render._charts` adds the indicator trend lines and the projection chart and
  keeps only the map / ranking / table explore panels.
- Charts for trend / projection: built by the backend as ApexCharts options
  (`charts/line.py` gains `projection(...)`), drawn by `report.js` like the
  others.

### Tests

- `projection.project`: exact slope/value on a straight line; R² gate; 0–100
  clamp; <3 points → None; running total → None.
- Insight rules on the hand-made frames (`tests/dashboard/helpers.py`):
  momentum counts, against-parent counts, focus place ordering and sentence
  parts, 2–3 insights per indicator with `level` first, no insight mentions a
  flagged place (Patna's 112%), every number in a sentence is listed in
  `numbers`.
- `view(sections=["insights"])` shape; default `/view` unchanged (existing
  tests).
- Heatmap: no `null` text for missing cells.
- Render: the new pages appear, heatmap panels absent, projection footnote
  present when a projection exists; printing test still ≥4 pages offline.

## Calls made by the author (check these)

- Fixed rules, not AI text.
- Up to 12 indicators get blocks; 3 insights each.
- Focus weights 0.5 / 0.3 / 0.2.
- Projections: straight line, ≥3 periods, R² ≥ 0.5, 90% range.
- Heatmaps no longer printed; Key Findings page merged into the new pages.
- Unreadable-id figures left out of insights with a note.
- The new block is opt-in on `/view`; the Dashboard screen is unchanged.
- Overall / Focus use the Dashboard's own candidate list (up to 40), blocks
  the first 12.
- Evidence prints only the main indicator's map, ranking and table.
- A district report describes the district among its state's districts.
- Projections only for the latest full period.
