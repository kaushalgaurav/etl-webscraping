# State reports (and a lighter dashboard refresh) — design

Date: 2026-12-01. Status: draft for approval.

## Why

After a survey is merged, the team wants to hand out a **report per state**
that reads like the nimbli Public Sector Dashboard: indicator cards on top,
the "Insights / decision support" bullets under them, then charts and tables.
It is for a **demo first**. Where it finally lives (our backend, the Laravel
portal, or both) is decided later, so the work must keep that choice cheap.

Today the nimbli dashboard's cards, period comparisons and insight sentences
are computed by the Laravel portal (it reads our merged rows through
`/etl-ingest/dashboard/<n>/data` and does the rest itself). Our backend has no
equivalent. To build reports here, the backend has to compute them.

## Goals

1. A **Report** page in the local test portal (`/ui`): pick a survey period and
   places, press Generate, get **one PDF per selected place**, each with
   **Download** and a disabled **Share** button (sharing comes later), plus
   **Download all (zip)**.
2. Each PDF: cards row → key insights bullets → the rest (trend, comparison,
   movers, table). Same reading order as the nimbli dashboard.
3. All numbers and sentences computed by the backend, by fixed rules, so the
   portal team can later call the same endpoints (JSON or PDF) through
   `/etl-ingest/...` pass-through routes.
4. A **light** upgrade of the test portal's Dashboard page: the cards row and
   the insights list on top of what it already shows, from the same backend
   calculation (so dashboard and report never disagree).

## Non-goals

- The real nimbli portal's screens (the frontend developer builds those).
- Sharing (button only, disabled).
- The India map (we hold no boundary files; add later if wanted).
- Cross-section scatter, distribution histogram, district scoreboard heat
  colouring: dashboard-only extras in nimbli, not needed for the report.
- Scheduling reports or emailing them.

## Anti-goals

- **No model writes a number or a sentence.** Insights are template sentences
  filled by code (the same rule as KPIs and Nima).
- **No summing across periods.** HMIS periods are cumulative
  (`MonthUpToJune` ⊂ … ⊂ `MonthUpToMarch`); a report always uses one period.
  (Summing them is why our KPIs tab shows 94.4M live births vs nimbli's 18.99M.)
- **No census double counting.** Every aggregate goes through
  `kpi/aggregation.py` (census once per district).
- **No migration needed.** Nothing new in the database schema.

## Approaches considered

- **A. Backend computes; test portal displays (picked).** One calculation feeds
  the dashboard JSON, the on-screen report and the PDFs. Any later placement
  decision is cheap.
- B. Compute in the test page's JavaScript and print to PDF. Fast demo, but the
  logic lives in a file that never ships and would be rewritten later.
- C. Backend builds only the PDF; dashboard untouched. Report and dashboard
  would compute separately and could disagree.

The user picked A, with the focus on the report and only a small dashboard
change.

## Decided with the user

- One PDF **per place** (state), not one combined PDF.
- Per-PDF Download; Share shown but disabled; built in our backend + `/ui` for
  the demo.

## Design

### Terms

- **Period** = one HMIS time slice `(report_year_hmis, period_hmis)`, e.g.
  `2019-2020 · MonthUpToMarch`. Labels: `MonthUpToJune` "Apr–Jun",
  `MonthUpToSeptember` "Apr–Sep", `MonthUpToDecember` "Apr–Dec",
  `MonthUpToMarch` "Full year (Apr–Mar)". Unknown period names are shown as-is.
- **Previous** (builder's call, see "Calls made" below) = HMIS's own
  previous-year figure carried on every HMIS row (`<column>_prev_hmis`, from
  `to_record_rows`), computed with the same KPI formula on the `_prev` columns.
  It exists even when only one year was fetched. Where a KPI's `_prev` column
  is missing, fall back to the same period name one financial year earlier
  from the survey's rows; if neither exists, there is no change. The trend
  chart's previous-year line uses the earlier year's rows and is left out when
  that year was not fetched. (The two can differ: HMIS revises figures, e.g.
  survey 5 Apr–Sep 2018-19 institutional delivery 89.9% as first published vs
  93.2% as republished next year. The card uses the republished one.)
- **Place** = All India or one state. State is the coalesced state dimension
  (`state_name_census` / `state_name_hmis`, as `/kpi/dimensions` already does).
- Census rows with no HMIS year (blank `report_year_hmis`) still count for
  census cards of their place; HMIS cards use only the chosen period's rows.

### Indicators: whatever the survey merged

Decided with the user after the first draft: the report, like the Dashboard,
is **not tied to Census or HMIS**. Any scraped site that was saved and merged
shows up. The figure list (`figures.catalog`) is:

- **Named figures**: the 28 fixed dashboard KPIs (`constants/dashboard_kpis.py`)
  whose columns the survey has, with their own formulas (sum, HMIS percentage
  averaged, population-weighted ratios, literacy over the 7+ base, gender gap
  as a difference).
- **Every other number column** in `dashboard_master` (Census, HMIS, Website),
  and every live feed's state figure in `dashboard_state`. A count is summed,
  a rate is averaged (never summed). Website feeds say which they are
  (`indicator_meta.kind`); otherwise the column name decides (pct / rate /
  ratio / per / share / coverage / vs = rate).
- State-only live figures use the source's own state numbers; India is their
  sum for counts only. A drill-down feed's state level also uses the source's
  state figure, never a sum of districts.
- Time follows the data: HMIS periods, or Website years when there's no HMIS,
  or no time at all (Census only). A year only Website rows have is listed as
  "(Website data only)" and is never the default.
- Aggregation goes through `kpi/explorer.aggregate`, the same rules the
  Dashboard's `/kpi/aggregate` uses.

- **Default card set** (nimbli's six, when the survey has them; otherwise
  other named figures, then Website figures, up to six): KPI-01 Total Population, KPI-03 Literacy
  Rate, KPI-10 Institutional Delivery Rate, KPI-12 ANC 4+ Coverage, KPI-21
  Infant Mortality Rate, KPI-23 OPD Utilization. The user may tick any of the
  28 (max 8 cards).
- **Headline indicator** (drives trend, comparison, movers, table): default
  KPI-10; selectable.
- **Direction** (for "improved / worsened", "needs attention"): lower is better
  for KPI-21, 22, 27, 28; neutral (no good/bad wording) for KPI-02, 06, 09, 15,
  25, 26; higher is better for the rest. Stored beside the KPI list.
- Census-only cards show "Fixed reference (does not vary by period)" and no
  change.
- Values over 100% keep the existing quality flag text.
- A ratio mixing HMIS and census (KPI-23 OPD, KPI-24 IPD) divides by the
  population of only the districts that have an HMIS value in that period, so
  non-reporting districts don't pull the rate down. Periods before Full year
  are year-to-date; the card and footer say "Apr–Jun, year to date".
- Our literacy rate uses the official 7+ base (≈73% India), so it will differ
  from nimbli's 63.1%. Deliberate; the report footer's definitions say so.

### Backend module `app/modules/dashboard_report/` (as built)

Files: `frame.py` (canonical places via the crosswalk, literacy base columns,
periods, explorer declarations), `figures.py`, `summary.py`, `insights.py`,
`fmt.py`, `pdf.py`, `service.py`, `router.py`. Endpoints as built:
`GET /options`, `POST /summary`, `POST /reports` (job `state_reports`),
`GET /reports/{id}`, `GET /reports/{id}/files/{slug}.pdf[?download=true]`,
`GET /reports/{id}/all.zip`. The original plan follows.


- `periods.py` — list a survey's periods (newest first) and places; label and
  previous-period helpers.
- `summary.py` — `build_summary(df, period, place, card_ids, headline_id)` →
  plain dict:
  - `cards`: id, name, domain, unit, value, previous, change (pp for % units,
    % for others), direction verdict, per-period values of the current year
    (for a sparkline), flags.
  - `trend`: headline value per period for the current and previous year (one
    line per year).
  - `comparison`: for a state report, the state vs India for every card; for
    All India, not present.
  - `groups`: headline value per sub-place (districts for a state, states for
    India), with previous and change, sorted best first by direction.
  - `movers`: top 5 improved and top 5 declined sub-places by change.
  - `insights`: list of `{kind: info|warn|up|down|note, text}`.
  - `meta`: survey, period label, previous label, data sources, merge date,
    generated-at (IST).
- `insights.py` — the sentence rules, each skipped when its data is missing:
  1. range: "<Headline> ranges from X in A to Y in B across N districts."
  2. needs attention: worst sub-place, with best for contrast.
  3. unusual values: sub-places beyond 3× IQR from the middle half.
  4. movers: largest improvement and largest decline vs previous.
  5. missing: "K of N districts have no value for this selection."
  6. for each card with a previous value: improved / declined by the change.
  7. state vs India (state report): above / below the national value.
  8. definition note for the headline (e.g. official_pct is an average of
     district percentages; >100% means an estimated base).
- `pdf.py` — reportlab A4 document, charts drawn with matplotlib (Agg backend)
  into PNGs in memory. Order: title band (place · period · survey) → cards row
  (value, change arrow, previous label) → Key insights → Trend chart → State vs
  India table/bars (state reports) → Sub-place bar chart for the headline →
  Biggest movers chart → Sub-place table (headline value, previous, change, and
  the other card values) → footer (sources, definitions, generated time).
- `service.py` — loads `survey.load_dashboard`, filters by place/period, calls
  the above; also the job body that writes one PDF per place.
- `router.py` (prefix `/dashboard-report`):
  - `GET /periods?survey_id=` → periods, places, the 28 indicators with
    availability.
  - `POST /summary` `{survey_id, period, place, cards?, headline?}` → summary
    JSON (dashboard page and on-screen report preview).
  - `POST /reports` `{survey_id, period, places: [..] | "all_states", cards?,
    headline?}` → 202 + job id (job type `state_reports`).
  - `GET /reports/{job_id}` → status and one entry per place: name, status,
    file url, error.
  - `GET /reports/{job_id}/{place_slug}.pdf`, `GET /reports/{job_id}.zip`.
- PDFs are written to `PLATFORM_REPORTS_DIR/state/<job_id>/<place_slug>.pdf`.
  The job's `result` records the file list. No new table.
- Job type `state_reports` dispatched in `jobs/service._run`; one place failing
  does not stop the others (its entry carries the error).

### Test portal (`/ui`, test_main only, its own commit)

- New sidebar entry **Report**: filters (period, places: All India / pick states
  / All states, cards, headline) → Generate → progress → a list with one row
  per place: name, status, **Download**, **Share** (disabled, "coming soon"),
  and **Download all (zip)**. Clicking a row shows the on-screen preview from
  `/summary`.
- Dashboard page: cards row + insights list on top, from `/summary` for the
  chosen period and state; the existing indicator bars stay.

### Testing

- Unit tests with small hand-made merged frames: period labels/previous,
  card values per place and period (census once per district, one period
  only), change and direction, each insight rule, movers ordering.
- PDF smoke test: builds, is a PDF, contains the place name.
- Endpoint tests: periods, summary, reports job end to end on the test DB.
- Local UI test: the Report page is served.

## Calls made (not discussed with the user; check these)

1. "Previous" comes from HMIS's own `_prev` columns first (see Terms).
2. The demo runs on **survey 101**: the only local survey with Census and HMIS
   merged (2019-2020 Full year, 35 states). Surveys 2 and 5 have two HMIS years
   but no census values.
3. `GET /kpi/dashboard` (the KPIs tab, which adds up all periods) is **not**
   changed: other callers may depend on it. Its period problem stays known.
4. OPD/IPD use only reporting districts' population (see Indicators).
5. "All states" makes one PDF per state; All India is its own choice in the
   places list.

## Left to the builder

- Exact chart styling, colours and page layout within the order above.
- Slug format for file names; zip built on request or kept on disk.
- How many sub-places the table and bar chart show before truncating.
- Wording of each insight sentence within the rules above.
