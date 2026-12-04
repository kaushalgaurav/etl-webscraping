# Analysis quality pass (pre-demo) — design

Date: 2026-12-02. Status: draft for approval.

## Why

On 2026-12-03 the meghealth.in (Meghalaya) client sees a demo built **only from
meghealth data**: no Census, no HMIS. The dashboard and report screens belong to
the Laravel team; the **numbers, figure details, insights and assistant answers
behind them are ours** and must be right. Nothing may be built for meghealth
alone: every change must hold for any website, live feed or source.

A read-only check of survey 102 (meghealth Mother feeds + ABDM + NHA) on
2026-12-02 found:

1. Only 6 of Meghalaya's 12 districts survive: post-2011 districts are not in
   `district_crosswalk.tsv` and are dropped at master **silently**.
2. Feed values are labelled with the financial year of the day we saved them
   ("95,121 deliveries in 2026-2027"). meghealth's feed requests carry **no date
   filter**: the values are running totals since the app started (East Khasi
   Hills deliveries 95,121 on 1 Dec, 95,157 on 2 Dec).
3. Insights rank districts by raw counts (largest district always "worst") and
   compare a state's count with the national total.
4. Figure details are wrong in places: percentages stored as counts, almost
   every figure's direction "neutral", names like "Expected Deliveries ·
   Pregnancy Status wise ANCs · Anaemic", "… (2)", "Pregnancy id".
5. The assistant chose `mean` for a count, showed district codes, and named the
   biggest district as the place to focus.

## Goals (before the demo)

1. **No silent district loss.** Unrecognised places are counted and named
   wherever the data is used (Save/Clean result, report, assistant).
2. **Honest period wording.** A figure whose source gives no period is
   described as "total as published on <date>", never as a financial year's
   value. Storage is unchanged (FY stays the join key for merge).
3. **Correct figure details** from a small, generic **indicator dictionary**:
   kind (count / rate), direction (higher is better / worse / neutral), clean
   name, period type (running total / current status / average or rate).
4. **Rate figures derived automatically** wherever both parts of a dictionary
   formula exist in the same source, e.g. maternal deaths per 1,000
   deliveries, high-risk share of expected deliveries. They appear as ordinary
   figures, so cards, insights, report and assistant all use them.
5. **Stronger insight rules**: rank by rates; share of state for counts; gap
   from state average for rates; concentration; unrecognised-place note; no
   count-vs-national sentences.
6. **Assistant**: counts are always summed and rates never summed (the tool
   decides from the figure's kind, not the model); tool results carry the
   period wording and readable names; "where to focus / worst" questions use
   rate figures when they exist; no district codes in answers.
7. **Laravel hand-off.** The demo runs on the real nimbli portal; another
   developer wires it to our endpoints today. `docs/frontend-guide.md` gets a
   short section on every new/changed field (period text, `period_type`,
   `concept`, derived-rate figures, `meta.unmatched`, new insight kinds), sent
   as early as possible, before the rest is polished.
8. **End-to-end run** on a fresh meghealth-only survey in the local database
   (user's OK, 2026-12-02): Save the meghealth Mother feeds → Clean → Master →
   Merge → report summary → assistant questions, with all 11 districts.

## Non-goals (after the demo, separate designs)

- One KPI engine on Bedrock for the KPIs tab, assistant and report (approach A,
  chosen 2026-12-02).
- Reading the period from request dates or page text, and asking a site again
  for past periods (backfill).
- Prediction.
- Model-suggested dictionary matches for unmatched figures.
- Indian languages / Khasi translation, speech to text.
- Redesigning the local `/ui` test portal: a separate design, next, after
  this one (user asked 2026-12-02; test_main only).

## Anti-goals

- No model computes a number or writes an insight sentence.
- No meghealth-specific code paths, names or field ids.
- A derived rate never mixes period types or sources: numerator and denominator
  come from the same Website table or the same site, both running totals (or
  both current status) and the same places.
- Nothing presented as an official indicator it isn't: "maternal deaths per
  1,000 deliveries" is not called MMR (MMR needs live births × 100,000).
- No migration. No change to stored values in `web_raw/clean/master`.

## Constraints

- The client sees the **real nimbli portal** (Laravel). A Laravel developer
  builds on our endpoints in parallel, so response shapes must stay
  compatible and the changes must be documented early (Goal 7). Our local
  `/ui` must show everything too, as the fallback and as the reference.
- The demo is tomorrow: only Goals 1–6, smallest safe change each.
- **Done 2026-12-02:** Meghalaya's post-2011 districts added to
  `district_crosswalk.tsv` (178 North Garo Hills, 179 South West Garo Hills,
  1710 South West Khasi Hills, 1711 East Jaintia Hills, 1712 Eastern West Khasi
  Hills) and West Jaintia Hills → Jaintia Hills (177) in `DISTRICT_ALIASES`;
  tests updated. 2011 boundary shapes don't exist for new districts: they go to
  `heatmap.off_map`, as today.
- Editing `.py` restarts the user's `--reload` server and fails running
  scans/saves: tell the user before the first edit.
- Claude API balance is low: no Claude calls in this work.

## Approaches

- **A. Indicator dictionary + derived rates in the shared figure catalog
  (picked).** One generic dictionary (concepts, words that match them, kind,
  direction, period type, formulas) is applied where figures are listed
  (`dashboard_report/figures.catalog`) and where the assistant aggregates.
  Report, Dashboard summary and assistant read the same figures, so they agree.
  Fixes Goals 3–6 with one mechanism.
- B. Hand-fix meghealth's stored names/kinds via Rename and add rate rules to
  insights only. Fast, but meghealth-specific and the assistant would still
  disagree with the report.
- C. Ask the model to classify every figure at read time. Generic but not
  deterministic, adds latency to every report, and the guard can't check it.

The user approved A's direction ("proceed", 2026-12-02) with the order: sheet
update, period labels, figure details + rate insights before the demo.

## Design

### Indicator dictionary (`app/constants/indicator_dictionary.py`)

Plain data, extendable without code (same spirit as `canonical_fields.py`).
**Not tied to one portal:** besides the hand-written concepts below, it is
seeded from lists the backend already holds for every state:
`hmis_indicators.tsv` (official HMIS labels), the 227 report indicators
(`kpi_catalog`) and the 28 dashboard cards (`dashboard_kpis`), so maternal,
child, immunisation, TB, disease, infrastructure and staff measures are known
whichever site they come from (user approved, 2026-12-02).
Each concept: `id`, readable `name`, `match` words/phrases (normalised, any
order), `kind`, `direction`, `period_type`. Seeded with maternal and child
health concepts common to HMIS-style dashboards: deliveries, institutional
deliveries, home deliveries, live births, expected deliveries, maternal deaths,
infant deaths, neonatal deaths, still births, ANC registrations (and by
trimester), ANC 4+, average ANC visits, high-risk pregnancies, anaemic,
teen mothers, age > 35, multigravida, TT doses, IFA recipients, active
mothers, immunisation (full), plus a generic `percentage` / `average` rule
for kind only.

Formulas: `{id, name, numerator concept, denominator concept, scale, unit,
direction}`, e.g. maternal deaths per 1,000 deliveries; infant deaths per
1,000 deliveries; institutional share of deliveries (%); high-risk / anaemic /
teen share of expected deliveries (%); ANC registered in 1st trimester share
(%).

Matching: a figure matches a concept when its clean name (and its table's name
when the figure name is technical) contains the concept's words; first match
by longest phrase wins; no match = unclassified (current behaviour kept). An
admin's stored `indicator_meta` kind (via Rename) overrides the dictionary.

### Figure details (catalog)

`figures.catalog` gives each Website figure: dictionary name (when matched,
else the cleaned readable label), kind, direction, period_type, concept id.
Name cleaning (generic): drop a trailing " (n)" copy marker; for a
"tab · table · figure" chain keep "figure" when it is meaningful alone, else
"table · figure"; technical figure names ("Pregnancy id", "ANC id") give way to
the table name (extends `readable_web_label`).

### Derived rates

After the catalog is built, for each formula whose numerator and denominator
concepts both match figures **of the same table or same site**, with the same
period_type and the same level, add a rate Figure: computed per place as
numerator ÷ denominator × scale **from summed parts** (ratio of sums at state
level, never an average of district rates). Its definition note names both
parts and says "as published on <date>" when the parts carry no period.

### Period wording

A Website figure has a period when its table has a year column / picked year
(table Save) — unchanged. A **live feed** without date information gets
`period_type` from the dictionary (default: running total for counts, current
for rates/averages) and its period text "as published on <as_of date>". The
report's period label for website-only data and the assistant's tool results
use that text instead of "2026-2027". Merge and storage still use FY.

### Insights (`dashboard_report/insights.py`)

- Headline default prefers a derived rate with a direction over a raw count.
- Rule 6 (vs national) only for rates.
- New: share of state for counts ("East Khasi Hills holds 23% of Meghalaya's
  deliveries"); concentration ("3 of 11 districts hold 60%"); gap from state
  value for rates; unrecognised places ("5 districts in the source are not in
  the district list: …").
- Wording for running totals says "total up to <date>".

### Unrecognised places

Master already drops unmatched places. Count and name them per table (from
clean rows without a match) and expose: Save/Clean result summary, report
`meta.unmatched`, insight sentence, assistant tool result.

### Assistant (`agent/capabilities/etl/tools.py`)

- `aggregate` decides sum/mean from the figure's kind (dictionary / meta); the
  model's `agg` is ignored when it contradicts it; derived rates aggregate as
  ratio of sums.
- `list_columns` / `find_indicator` return readable names, kind, direction,
  period text, and derived rates.
- Tool results never include district codes; period text replaces the FY.
- Prompt line (ETL capability prompt): for "worst / where to focus / compare"
  questions prefer a rate figure when one exists, and say what it is based on.
- Number guard unchanged.

## Testing

Unit tests with hand-made frames: dictionary matching (incl. no match), name
cleaning, kind/direction override by meta, derived rate only when same source
+ same period type, ratio of sums, insight rules (share, concentration, gap,
no count-vs-national, unrecognised places), assistant aggregate forcing sum
for counts. Existing tests stay green. Then Goal 8's end-to-end run on a fresh
meghealth-only survey, compared with today's survey 102 output (6 districts,
count rankings, FY labels).

## Calls made (not discussed with the user)

1. Dictionary lives in code as data (like `canonical_fields.py`), not a DB table.
2. Feed figures without dates default to "running total" for counts.
3. Rates use deliveries as denominator where live births are absent, named
   honestly ("per 1,000 deliveries").
4. Derived rates only within one source/site.
5. **Who set a kind:** kinds written automatically at Save don't override the
   dictionary (that is how percentages became counts). From now on Rename marks
   its changes in `indicator_meta` (`"set_by": "admin"`, JSON only, no
   migration); only marked values override the dictionary.
6. **API shape stays compatible:** period `key`s, figure ids, card and headline
   ids keep their current values. New wording goes into the existing text
   fields (`label`, insight `text`); new details are added as new fields
   (`period_type`, `concept`, `meta.unmatched`). Derived rates get stable ids
   `rate_<formula id>__<web table id>` so a caller can save them.
7. **Period types inside one table:** a share whose numerator and denominator
   come from the same Website table is allowed (same feed, same moment, same
   meaning of "total"). Across tables both parts must have the same period type.
8. **No "change versus previous" for running totals without dates:** cards,
   movers and trend leave them out instead of comparing financial years.
   "Added since <earlier date>" from two snapshots is after-demo work.
9. **Unrecognised places: Website data only.** Census and HMIS keep their own
   handling.

## Left to the builder

- Exact dictionary entries and match words beyond the list above.
- Sentence wording within the rules.
- How unrecognised places are counted (from clean vs master rows).
