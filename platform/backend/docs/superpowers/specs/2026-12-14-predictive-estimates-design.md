# Predictive estimates ("Looking ahead") — design

Date: 2026-12-14. Status: approved direction, design for review.
Test evidence: throwaway scripts in the session scratchpad (`forecast/`), summarised in §3.

## 1. Intent

Admins who open a survey's Dashboard want to see where key figures are likely to be
next year and the year after, based on the survey's own past values. Example: Meghalaya
infant deaths reported, and the share of each cause. This works for any survey,
whatever it merged: HMIS, Website tables, live feeds, uploads.

Every estimate is shown as **an estimate with a likely range, not a certainty**. The user
asked that it be presented as "predictive numbers, not necessarily what will occur next year".

## 2. Goals, non-goals, anti-goals

**Goals**
- Estimates for the next 1 and 2 periods (years) for each figure with enough history, at
  every place the Dashboard can show: All India, a state, a district.
- One ready-made forecasting model for every kind of survey data: **Amazon
  chronos-3-mini** (Apache-2.0), run on our own server's CPU.
- Shown on the Dashboard (new "Looking ahead" section) and in the PDF report (replacing
  today's straight-line projections).
- Instant on screen: estimates are computed in the background after each merge and stored.

**Non-goals (v1)**
- Nima (chat) answering "what will X be next year". Later, reading the same stored estimates.
- Related indicators feeding the model (births, ANC… as inputs). They did not improve
  guesses in the test (§3), so they are left out.
- "What if" scenarios (sliders), targets, alerts.
- Hosting on SageMaker/Bedrock, or the base/large models (they need a GPU; mini was as good
  as small in the test, so bigger is not expected to help with our short series).
- A forecast while someone is viewing the Dashboard.

**Anti-goals (a failure even if it works)**
- An estimate shown without its range or without the "estimate" wording.
- An estimate built across a known break in the data (e.g. HMIS format change), or from too
  few points, or one whose range is so wide it says nothing.
- A model (LLM or other) writing sentences or numbers anyone reads, other than the forecast
  values themselves. Sentences are fixed templates filled by code.
- Summing estimates in ways the dashboard never sums values (e.g. adding state rate
  estimates into an India rate).
- Slowing down or breaking a merge, the Dashboard or a scan because forecasting failed.

## 3. Evidence (test, 2026-12-14)

Real HMIS F.1 full-year reports 2008-09…2019-20 (Meghalaya state + 11 districts, and every
state's All-India row; 102 indicators with all 12 years), plus quarterly values for Meghalaya
(cumulative reports differenced). A year (or four quarters) was hidden and each method guessed it.

| Method | Yearly: typical miss | Quarterly → next year's total: typical miss |
|---|---|---|
| Same as last year | 7.8% | 13.4% (last quarter) / 11.1% (same quarter last year) |
| Our straight line (PDF today) | 12.2% | – |
| AutoETS (statsforecast) | 10.0% (refuses short series) | 11.2% |
| Chronos-2 | 8.8% | 12.8% |
| Chronos-3 small | 7.9% | 10.1% |
| **Chronos-3 mini** | **8.2%** | **9.5%** |

- Range honesty (share of real values inside the "likely" band, target ≈80%):
  chronos-3-mini yearly 87% with the 5–95% band, quarterly 84% with the 10–90% band.
- On yearly data nothing beats "same as last year" by much: estimates there are mostly
  "about this level, within this range". Finer periods (quarters) help clearly.
- Infant deaths and cause shares are noisy (~20% typical miss for every method).
- Related indicators as model inputs (Chronos-2): 20.4% → 20.0%, same as "last year" (20.0%).
- "Pick the best method per series from the past" did not help (too few points).
- chronos-3-mini: ~0.75 GB peak RAM, ~30 s for ~5,000 series × several runs on a laptop CPU;
  install ~1.5 GB (PyTorch) + ~200 MB model file.

## 4. Approaches considered

| | Approach | Trade-off |
|---|---|---|
| A | **Fixed sentences filled by code + stored model estimates, new Dashboard section and PDF page** | Instant, same answer every time, nothing unchecked; wording is plain |
| B | A plus an AI-written paragraph per place and figure | Reads more naturally; model calls per place × figure, slow first time, adds risk; the Dashboard never runs a model at view time |
| C | Only via Nima in chat | No new screen; nobody sees it unless they ask |

**Chosen: A** (my recommendation; the user moved straight on to the model choice and then said
"proceed"). C can be added later on the same stored estimates.

Model approaches considered: own straight line (today's PDF; worst in test), statistical
auto-models (AutoETS: refuses short series, narrow ranges), Chronos-2, Chronos-3 small/mini,
paid TimeGPT (data leaves our servers). **Chosen by the user: chronos-3-mini on our server.**

## 5. Decisions

### 5.1 What gets an estimate
- Every figure of the survey's dashboard `Context` (`ctx.figures`, not the ≤40 per-view
  candidates, which depend on filters) **except**: Census-only figures, `undated` figures, running totals with no period
  (`period_type == "running_total"` without a previous mode), figures whose label isn't
  readable (`insights.readable`).
- At every place: All India, each state, each district that has values.
- The value forecast is **exactly the value the Dashboard shows** for that place and period
  (`dashboard_report.summary.scope_values` per period slice: totals for counts, total ÷ total
  for rates with a formula, the sources' own state values for live feeds). Estimates therefore
  sit on the same line as the cards and charts.
- A rate is forecast as a rate (not rebuilt from forecast counts) in v1.

### 5.2 Which periods (the series)
- **Yearly** by default: one value per full year (`rules.distinct_slices` logic: full-year
  slices `MonthUpToMarch`, or year-only Website / upload / live-feed years), all of them:
  not capped at 8 like `distinct_slices`.
- **Quarterly** for HMIS counts when every year in the history has all four cumulative periods
  (`MonthUpToJune/September/December/March`): quarter = this cumulative minus the previous
  one in the same year. Forecast 8 quarters; next-year estimate = sum of its 4 quarters.
  Quarterly lower/upper bounds are not summed (not valid for a range); the yearly range for a
  quarterly series is taken from the model's 10% / 90% quantiles of each quarter combined
  using **(builder's call, see §8)**. Percentages always yearly.
- A year that is only partly in (latest period is not `MonthUpToMarch`): with quarterly
  data the current year gets an estimate for the full year (known quarters + estimated
  remaining ones); with yearly data the partial year is not used as a point, and the first
  estimated year is the current one.
- Flagged values (`trust`: > 100% for a "%" figure, negative counts) are treated as missing
  points.

### 5.3 Refusal rules (no estimate, reason stored)
- Fewer than **5** usable yearly points (or 8 quarters) after the rules below. (My call: the
  test used ≥5; the old PDF rule of 3 is too few.)
- **Data break**: reuse the query-mode break detector (`agent/query/breaks.py`: ×3 for counts,
  25 points for %, most districts moving the same way). Only points after the latest break are
  used; if that leaves too few, refuse ("the way this figure is counted changed in 2017-18").
- **Too irregular**: the likely range is wider than the estimate itself (hi − lo > |estimate|).
  Show "Too irregular to estimate" instead of numbers.
- The model or its environment is unavailable → no estimates, a note (§5.7).

### 5.4 Model call
- `amazon/chronos-3-mini`, `device_map="cpu"`, `predict_df` with `prediction_length` 2 (yearly)
  or 8 (quarterly), default cross-learning (as in the test).
- Quantiles: yearly **0.05 / 0.5 / 0.95**; quarterly **0.1 / 0.5 / 0.9**. Shown as
  "likely between X and Y (about 8 in 10)". Clamp: "%" figures to 0–100, counts ≥ 0.
- Series are grouped by figure for one call per figure (all places of a figure together), so
  cross-learning only mixes places of the same figure. (My call: the test mixed all series;
  grouping by figure is the safer default and should be re-checked once by the backtest script.)

### 5.5 How it runs
- New job type **`dashboard_forecast`**, queued right after `dashboard_prepare` is queued in
  `prepare.enqueue_after_merge` (same "skip if one is already queued for this survey" rule; never
  fails the merge). Also `POST /dashboards/{id}/forecast` (202) to re-run by hand.
- Runs on its **own single worker** (like `_report_executor`), so only one forecast runs at a
  time and it never takes a slot from fetches/merges.
- The job (in the app process) builds the series from the dashboard `Context` and writes them
  to a Parquet file in a temp folder, then starts a **separate process** using its own Python
  environment (`PLATFORM_FORECAST_PYTHON`, e.g. `.venv-forecast/bin/python`) running a small
  standalone worker script (`app/modules/forecast/worker.py`, imports only pandas + chronos;
  no app imports). The worker loads the model, forecasts, writes a result Parquet file, exits.
  The job reads it and stores rows. Why: PyTorch stays out of the web server (~0.7 GB is
  returned after each run), and Chronos needs `transformers>=5`, which clashes with
  `sentence-transformers==3.3.1` in `requirements-rag.txt`.
- Timeout for the worker: `PLATFORM_FORECAST_TIMEOUT_SECONDS` (default 600); killed on timeout,
  run marked failed.
- Network: the worker runs with `HF_HUB_OFFLINE=1`; the model is downloaded once at setup
  (`scripts/forecast_setup.py` or a documented command) into `PLATFORM_FORECAST_MODEL_DIR`.
- Settings: `PLATFORM_FORECAST_ENABLED` (default true), `PLATFORM_FORECAST_PYTHON`,
  `PLATFORM_FORECAST_MODEL` (default `amazon/chronos-3-mini`), `PLATFORM_FORECAST_MODEL_DIR`,
  `PLATFORM_FORECAST_TIMEOUT_SECONDS`.
- Setup files: `requirements-forecast.txt` (`chronos-forecasting>=3.0,<4`, `pandas[pyarrow]`),
  installed into the separate environment. CLAUDE.md gets the setup lines.

### 5.5a Size and time budget (my call)
A nationwide HMIS survey can have ~200 figures × ~680 places (≈130k yearly series, plus
quarterly). The job therefore works **figure by figure, in order of importance** (cards'
figures first, then the rest), and within a figure **India + states first, then districts**.
Results are **stored as they finish**: a run that hits its overall budget
(`PLATFORM_FORECAST_TIMEOUT_SECONDS`, default 1800) ends `partial` and keeps what it has; a
place/figure without an estimate simply gets no panel. Only a crash with nothing stored is
`failed`. Whether the worker process is started once per figure or once for the whole run
(reading batches) is the builder's choice.

### 5.6 Storage (new tables, prefix `dash_` so Alembic sees them)
- `dash_forecast_runs`: id, survey_id, merged_dataset_id (the merge it was built from),
  status (queued/running/succeeded/partial/failed/unavailable), model id, counts (series, estimated,
  refused by reason), seconds, error, created/finished.
- `dash_forecasts`: run_id, survey_id, figure_key (stable key, `meaning.stable_key`),
  place_key (`india` / `s:<state name>` / `d:<state name>|<district name>`, the dashboard's own place names, as built: written and read by the same code), freq (year/quarter), last_actual_label,
  history_points, target_label (e.g. `2020-2021`), step (1/2), value, low, high,
  status (`ok` / `irregular`), refused_reason (null when estimated).
- Only the latest succeeded or partial run per survey is read; older runs' rows are deleted
  when a new run finishes with anything stored. The Dashboard shows estimates only when the run's `merged_dataset_id` equals the
  latest merge; otherwise "Estimates are being updated" (no stale numbers).
- Migration generated with `alembic revision --autogenerate`, **not applied** (user applies).
  Missing tables → the job records nothing and the Dashboard shows no section (warning), like
  the other `dash_` tables.

### 5.7 What admins see

**Dashboard** (`POST /dashboards/{id}/view`): new section `sections.ahead`, added to the
default `SECTIONS` in `service.py` (callers may leave it out through the existing `sections`
parameter; no new saved setting), for the current filters' place:
- Up to 6 panels: the selected indicator first, then the cards' figures, then others with
  estimates (best history first: most points).
- Each panel: ApexCharts line (actual solid, estimate dashed, range band; reuse
  `charts/line.projection`) + one fixed sentence, e.g.
  - Steady direction: "Estimate for 2020-21: about 2,450 infant deaths reported (likely
    2,100–2,800). It has been rising in recent years."
  - Range contains the latest value: "Estimate for 2020-21: about the same as now, 2,450
    (likely 2,100–2,800)."
  - Irregular: "Too irregular to estimate: values have moved between 740 and 2,524."
  Direction words ("improving / worsening") follow `meaning.direction`; neutral figures get
  "rising / falling".
- Section footnote, word for word: "Estimates from past values by a forecasting model
  (Chronos). Not a certainty: real values depend on what changes."
- Shown when the selected period belongs to the **latest year** in the survey, whether its
  full-year slice or a part-year slice (the Dashboard opens on the newest slice, often a part
  year). The solid "actual" line ends at the last full year (yearly series) or the last known
  quarter (quarterly series); the first estimated year is the one §5.2 gives. A period from an
  earlier year shows the note "Estimates are shown for the latest year only." (My call: today's
  PDF rule, latest full year only, would hide the section on the default view.)
- A period-level filter by theme/indicator applies like other sections.
- `docs/dashboard-frontend-guide.md` gets the new section (fields, wording rules, chart).

**PDF report**: both places that use `dashboard/projection.py` today switch to the stored
estimates for the report's place, with the new wording: the "Looking ahead" page
(`insights.build` → `projections`) and the projection sentence in each indicator block of the
"Indicator by indicator" pages (`insights.indicator_block`). `render.py` and `localize.py` keep
reading the same `projections` / insight shapes, so Hindi goes through the existing path.
`projection.py` and its tests are removed; report tests are updated for the new sentences.
(My call: keep the content, change the source.) Footnote replaced by the
one above. Hindi: sentences go through the existing localisation like other insight sentences.

**Not changed**: cards, findings, explore panels, Nima.

### 5.8 Checks and tests
- Tests never load PyTorch: the job's worker call is injectable (a fake forecaster returning
  fixed quantiles), like `llm.client.set_client`.
- Unit tests: series building (yearly / quarterly differencing / partial year / flagged points /
  break cut), refusal rules, clamping, sentence choice, storage replace, stale-merge hiding.
- `scripts/forecast_backtest.py`: repeat §3's hide-and-guess check on a survey's own data
  (real model; reports typical miss and range honesty vs "same as last year"). Run by hand.

## 6. Constraints
- No migration is applied by us; generated only.
- Server memory: ~0.75 GB extra while a forecast runs (plus a possible Chromium at the same time).
- Disk: ~1.5 GB environment + ~200 MB model.
- Python ≥3.10 (backend venv is 3.10; chronos-forecasting requires ≥3.10).
- HMIS F.1 tree ends at 2019-20 on the site; surveys may also carry later years from other
  folders/sources — the design does not depend on which.

## 7. Rollout
1. Code + migration (generated). 2. Server: create `.venv-forecast`, install
`requirements-forecast.txt`, download the model, set `PLATFORM_FORECAST_PYTHON`. 3. User applies
the migration. 4. Re-run merge (or `POST /dashboards/{id}/forecast`) for existing surveys.
5. Laravel draws `sections.ahead`.

## 8. Left to the builder
- How to combine quarterly quantiles into a yearly range (e.g. ask the model for many quantiles /
  sample paths and sum per path if the pipeline offers samples; else a documented approximation),
  checked with the backtest script for ~80% honesty.
- Exact module layout under `app/modules/forecast/` (series building, job, worker, storage).
- The break check: `agent/query/breaks.py` returns a sentence, judges district rows only and runs
  on the query view; adapt or extract its rule (×3 counts / 25 points %, most districts moving
  together) so it gives the break year for the dashboard `Context` series.
- Range on the chart: `charts/line.projection` draws dotted low/high lines; a shaded band is
  optional.
- Panel ordering ties, chart colours (theme), and the exact sentence thresholds for "rising /
  falling" (suggestion: slope sign of the model's median over the 2 steps vs the last value,
  "about the same" when the range contains the last value).
