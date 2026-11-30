# Nimbli AI agent, part 1: automated ETL → dashboard → report

Date: 2026-11-23 · Status: approved for planning (user, 2026-11-23) · Branch: feature/website-warehouse

## 1. Why

The client wants research.nimbli.ai to run itself. Today a person walks every
step by hand on the portal: Fetch Data → (Quality / Clean) → Merge Data → KPIs →
Dashboard. The client's ask (user, 2026-11-23): for a dashboard built from, say,
HMIS + NFHS + Census, the data should refresh **daily or weekly** on its own,
through fetch, clean, merge, KPIs and dashboard, and a report should come out of
it. A chat panel in Nimbli should let a user ask anything about the dashboard
("what's new?", "what was this two years ago?") and change the flow by prompt
("add NFHS district data to this dashboard").

The whole Nimbli flow, agent included, will be white-labelled to other
partners, so everything here must work per partner, with no data
crossing between them.

This document covers **only the ETL + dashboard + report flow**. Survey creation
and monitoring are later parts.

### Decisions already made (earlier sessions, recorded here so they are not reopened)

- Model: **gpt-oss-120b, untrained, on AWS Bedrock, Mumbai region**
  (OpenAI-compatible API, tool calling, 128K input / 16K output, reasoning level
  low/medium/high). Data stays in India.
- **RAG + tools, no fine-tuning / RL.** Vector search on **pgvector** with
  **Hugging Face embedding models** (no Bedrock embedding model).
- Agent shape: **chat front door + fixed workflows** ("approach B" of the
  2026-11-21 discussion): ordinary code runs the fixed steps; the model only
  does the judgement parts; nothing that changes data happens without the
  user's approval.
- **The model never produces a number.** All numbers come from the existing
  deterministic code (this repo's existing rule, see CLAUDE.md "KPIs: LLMs
  never compute numbers").

## 2. What exists today (and what's missing)

| Step | Exists as | Gap for automation |
|---|---|---|
| Fetch | `POST /ingest/fetch` (Census API, HMIS crawl, CSV/API/HTML), `POST /scrape/scan` + `/import` (Website tables) — background jobs | One call per source, triggered by a person. Nothing remembers a survey's sources (a survey is only an integer here; the portal keeps its Fetch Data form). |
| Clean / master | `POST /warehouse/{connector}/clean`, `/master`, `/rebuild` | Separate calls. |
| Merge | `POST /datasets/merge` → `dashboard_master` | Separate call. |
| KPIs | `GET /kpi/dashboard` (28 fixed cards), `POST /kpi/compute` (227 template indicators), `POST /kpi/aggregate` | Recomputed live on every call; no stored values. |
| Dashboard | Drawn by the **Laravel portal** (another team) from `dashboard_master` | Ours to refresh the data; not ours to change the screen. |
| Report | `GET /kpi/{id}/export/pdf`: one-page PDF of one KPI request | Not tied to a refresh, no "what changed". |
| Schedule | — | Nothing. Jobs run on an in-process 2-thread pool and die on restart (`reap_orphaned_jobs` marks them failed). |
| History | — | Re-fetching a survey **replaces** its rows. No record of what the dashboard said last week. |

Two behaviours the automation must respect:

- **A Census fetch deletes the survey's raw rows before downloading**
  (`ingestion/service.py:268`), and an HMIS fetch does similar per branch
  (`:134`). A refresh that fails halfway leaves raw partial. Clean/master and
  `dashboard_master` still hold the previous good data until rebuilt.
- **HMIS crawl is a planning job**: it queues one child job per branch and
  "succeeds" when they are queued, not when data has arrived. Branches already
  ingested are skipped (so a weekly crawl only pulls new periods).

## 3. Goals, non-goals, anti-goals

**Goals**

1. Each survey has a saved **pipeline**: its sources (with their exact fetch
   settings), which connectors to merge, the KPIs to compute, report settings,
   and a schedule.
2. A **scheduler** runs a pipeline daily or weekly with no person involved:
   fetch → clean + master → merge → KPIs → checks → snapshot → report.
3. Every run is **recorded step by step** (what ran, rows, time, errors) and
   leaves a **snapshot** of its KPI values, so "what changed" and "what was it
   on date X / in period Y" can be answered later.
4. Every successful run produces a **report** (PDF).
5. A **chat** endpoint answers questions about a survey's dashboard from
   snapshots and the warehouse, and lets the user **propose changes** (add or
   remove a source, change the schedule, run now) that only take effect once
   they approve.
6. An existing survey can be turned into a pipeline **without re-entering it**
   ("adopt": built from the survey's past fetch jobs).

**Non-goals (this part)**

- Survey creation and monitoring flows.
- Changing the portal's screens. The portal team builds the chat panel and the
  pipeline/report screens on top of the API in §11.
- New connectors for unusual websites (still an engineer's job, once per kind).
- Fine-tuning or RL.
- Moving the existing Claude-based KPI generation (`kpi/claude_client.py`) or
  Gemini (`ai_data`) to Bedrock. They keep working as they are.
- Keeping full copies of raw tables per run (hmis_raw runs to millions of rows;
  see §7 for what is kept).

**Anti-goals (a failure even if it "works")**

- A number written by the model that the code did not compute.
- A failed or half-finished refresh replacing a working dashboard.
- The agent changing a survey's sources, schedule or data without an explicit
  approval. (Scheduled runs of an already-approved pipeline are fine.)
- One partner's chat or report seeing another's data.
- The model writing code, SQL, or connector logic at run time.
- A silent failure: a run that broke must say so, in the run record and the report.

## 4. Approaches considered

| | How | Trade-off | Verdict |
|---|---|---|---|
| A. One free-roaming agent | Model gets fetch/clean/merge/KPI tools and decides the steps every run | Quick to build, but a weekly refresh is the same steps each time, so letting a model choose them adds failure without adding value; hard to test; can damage data | Rejected |
| **B. Saved pipeline + deterministic runner + scheduler; model at the edges** | Code runs the fixed steps; the model only routes chat, drafts new source settings, explains anomalies and writes the report summary | Predictable, testable, reuses all existing step code; a little more upfront design | **Chosen** (the agent shape already agreed; the user left the how to us) |
| C. External workflow engine (Airflow / Prefect / Temporal) | Pipeline as a DAG in a separate system | Durable, has its own UI, but new infrastructure to run per white-label client and duplicates the existing job system | Not now; revisit if runs outgrow one server |

## 5. Shape of the system

```
                ┌──────────── Nimbli portal (Laravel) ────────────┐
                │ chat panel · pipeline screen · run history ·    │
                │ report download · approve/reject buttons        │
                └───────────────┬─────────────────────────────────┘
                                │ server-side calls (as today)
┌───────────────────────────────▼──────────────────────────────────────┐
│ FastAPI backend (this repo)                                          │
│                                                                      │
│  agent/        chat loop, tools, pending actions ──► llm/ (Bedrock)  │
│     │ read tools                 │ approved actions                  │
│     ▼                            ▼                                   │
│  pipelines/    pipeline config · runner · scheduler · snapshots ·    │
│                checks · report                                       │
│     │ calls existing services directly (not over HTTP)               │
│     ▼                                                                │
│  ingestion · scraping · warehouse (census/hmis/web) · merging · kpi  │
└──────────────────────────────────────────────────────────────────────┘
```

New modules: `app/modules/workflows/` (generic engine + the ETL refresh
workflow; "pipeline" in this document = an ETL refresh workflow),
`app/modules/agent/` (generic chat core + the ETL capability), and a small
`app/llm/` client. Everything lives in this backend because the steps it drives
are here; the portal only adds screens. §15 explains how survey creation and
monitoring plug into the same two engines later.

## 6. Pipelines and the runner

### 6.1 The pipeline (one per survey)

Stored in a new table. Contents:

- `survey_id`, `partner_id` (see §10), `name`, `enabled`, `version` (bumped on every
  approved change; each run records the version it used).
- `sources`: a list. Each entry is either
  - a **fetch source**: a `FetchRequest`-shaped dict (exactly what
    `POST /ingest/fetch` takes today, validated by the same Pydantic model), or
  - a **website source**: page URL + the saved import mapping per table
    (district column, state/state column, year/year column, indicator column),
    i.e. what `POST /scrape/scans/{id}/import` was given.

  Each source also has a **refresh policy** (builder-check call, 2026-11-23):
  - `once`: fixed data that never changes (Census 2011, NFHS-5). Fetched on
    the first run, or when a user asks; scheduled runs skip it and reuse its
    master. Avoids deleting and re-pulling an all-India Census daily for nothing.
  - `recent_years: N` (HMIS, default 2): every run re-pulls the current and
    previous financial year, because the current year fills in month by month
    and today's crawl skips any year folder already ingested. Older years are
    left alone. Needs a new **replace-one-year** path (today the only option is
    `refresh=true`, which wipes every year of the survey).
  - `every_run`: re-fetched each time (CSV/API sources that update in place).
- `merge`: connectors to merge (census / hmis / web tables), merged-data name,
  "rebuild master first" (always true for scheduled runs).
- `kpis`: which KPI sets to compute: the 28 dashboard cards and/or template
  themes. (If the survey-specific KPI set from
  `2026-11-12-cross-source-kpis-design.md` lands, a pipeline can point at it.)
- `report`: on/off, which levels to include (India/state/district).
- `schedule`: `daily` / `weekly` (+ weekday) / `manual`, a time of day,
  timezone Asia/Kolkata. Stored as `next_run_at` too.
- `checks`: thresholds for §6.4 (defaults supplied).

**Adopt an existing survey:** build a draft pipeline from the survey's past
jobs. Every fetch job already stores its full request in `result.request` (with
`survey_id`), and imports store their mapping. Take the latest request per
distinct source, show the draft, and save it on approval. This means existing
portal surveys become schedulable without the portal team changing Fetch Data.

### 6.2 A run

New job type `pipeline_run`, plus run and step records (new tables). A run
executes **inside one job thread, calling the existing service functions
directly**: not by enqueuing more jobs and waiting on them, which would
deadlock the 2-worker pool.

Runs can take hours (HMIS branches, browser scans), so they get their **own
single-thread pool**, separate from the existing 2-worker pool; otherwise two
scheduled runs would block every portal fetch and Website search. Pipelines
queue behind each other in that pool, and default schedule times are spread
through the night (01:00–05:00 IST) rather than all at one time
(builder-check call; expected scale: a handful of scheduled surveys per
deployment). Steps, in order:

1. **Fetch** each source, one after another (stays polite to government sites,
   as the 2-worker cap intends).
   - Census, CSV/API/HTML: `ingestion_service.run_fetch`.
   - HMIS: the crawl's branch planning, then each branch fetched in the run's
     own thread, per its `recent_years` policy. Note the existing skip check
     looks for a finished per-branch `Job` row; in-thread fetches don't create
     one, so the runner must record branches in a way that check (and the
     portal's own crawls) still recognise.
   - Website: re-scan the page, match each saved table to a finding, re-import
     with the saved mapping. If a saved table can't be matched (the page
     changed), that source is marked `needs_review` and the run continues with
     the last good data for it.
2. **Clean + master** for each connector touched, for this survey only
   (`build_clean` + `build_master`).
3. **Merge** into `dashboard_master` (existing merge code).
4. **KPIs**: compute the chosen sets with the existing deterministic code,
   overall, by state and by district, per period. Website tables (e.g. NFHS)
   are not covered by the 28 cards or the template (their NFHS indicators are
   all `unavailable`), so each Website indicator is also stored as a plain
   value per district / state / India per year through `kpi/aggregation.py`
   (builder-check call). When the survey-specific KPI set
   (`2026-11-12-cross-source-kpis-design.md`) is built, pipelines use it
   instead; it is not a prerequisite.
5. **Checks** (§6.4).
6. **Snapshot** (§7).
7. **Report** (§8).
8. **Notify**: the run record is the notification for now (the portal polls/
   lists runs). Email etc. later.

Each step writes a step record: status, start/end, rows/columns, dataset ids,
warnings, error.

### 6.3 Failure rules

- A source's fetch fails → that source is marked failed; **do not rebuild
  clean/master for that connector** (its clean/master still hold the last good
  data; raw may now be partial: record that). Other sources carry on.
- If any source failed, the run still merges and reports, but the run status is
  `partial` and the report says plainly which source is stale and since when.
- Merge fails → `dashboard_master` is untouched (the merge only replaces the
  survey's rows on success; the builder must confirm this holds and make it
  hold if not). Run is `failed`; no snapshot; a short failure report.
- Only one run per survey at a time. A run that would start while another is
  going is skipped and logged.
- Restart mid-run: the existing reaper marks the job failed; the run record is
  marked `interrupted`; the scheduler does not immediately retry (next slot), but
  "run now" is available.

### 6.4 Checks (code, not model)

Compared with the previous successful run of the same pipeline:

- Row count per source dropped by more than X% (default 20%) → warning.
- A column used by a KPI disappeared → that KPI `unavailable`, warning.
- Districts matched dropped (crosswalk misses rose) → warning.
- A KPI moved more than Y% (default 25%) at India/state level → flagged as an
  anomaly (could be real, could be a source glitch).
- New periods arrived (e.g. HMIS 2026-27 first appears) → noted as "new".

Warnings never stop a run; they go into the run record and the report. The
model may be asked to *explain* an anomaly in words (§8), never to decide it.

### 6.5 Scheduler

A small background thread started with the app. Every minute it claims due
pipelines (`enabled` and `next_run_at <= now`, claimed with a conditional
update so two processes can't both take one), enqueues a `pipeline_run`, and
sets the next `next_run_at`. Missed slots during downtime → one catch-up run on
startup, not one per missed slot.

## 7. History: snapshots

Two kinds of "past" users will ask about:

- **Data periods**: "what was institutional delivery in 2023-24?" The data
  itself carries years/periods (HMIS keeps every year it has fetched; Census is
  2011), so this is answered from the warehouse/KPIs by period.
- **Refresh history**: "what changed since last week?", "what did the dashboard
  say in March?" That needs what we stored at each run.

Per successful run, store in a new long table `kpi_snapshots`:
`run_id, survey_id, kpi_key, level (india|state|district), place_key
(state name / district unique_id), period (year or year+period), value, unit,
source, available, quality_flag`.

Plus per run: source row counts, data coverage (earliest/latest period per
source), warnings, pipeline version. Kept indefinitely (small: thousands to
low hundreds of thousands of rows per run).

"What changed" = code diff of run N vs run N-1: new periods, KPI changes,
sources added/removed/failed. Stored with the run so chat and report read the
same thing.

Not kept: full copies of raw/clean/master per run. Reconstructing an old
dashboard beyond its KPIs is out of scope.

## 8. The report

One PDF per run (reportlab, already a dependency), stored on disk under
`data/exports/reports/`, linked from the run record. Sections:

1. Header: survey, run date, pipeline version, data coverage per source.
2. What's new: new periods, added/removed sources, failures (plain sentences
   built by code from the diff).
3. Summary paragraph (model, see below).
4. Headline KPIs: India (and chosen states) with value, change since last run,
   change since previous period.
5. Biggest movers: top/bottom states and districts per headline KPI.
6. Data issues: warnings and anomalies from §6.4; stale sources.
7. Sources and timestamps.

**The summary paragraph** is the only model-written part. The model receives
the computed facts as JSON (the diff, headline values, anomalies) and writes 1-2
short paragraphs. A **number guard** then checks every number in the text
appears in the facts (allowing rounding); if any doesn't, the paragraph is
replaced by a code-built fallback ("3 KPIs rose, 2 fell; largest change: …").
If the model is unreachable, the fallback is used and the report still comes
out.

The 227-indicator report template, filled in per district/state, is a natural
later addition (`POST /kpi/compute` already computes it); not in this part.

## 9. The chat agent

### 9.1 Request / response

`POST /agent/chat` with `survey_id`, `partner_id`, `user_id`, `conversation_id`
(optional), `message`. Reply: `text`, `sources` (run ids, KPI keys, tables used),
and optionally `pending_action` (id + a plain description + preview) for the
portal to show Approve / Reject. `POST /agent/actions/{id}/approve|reject`.

### 9.2 How a message is handled

A tool-calling loop on gpt-oss-120b (reasoning `low` for Q&A, `medium` for
drafting a source), max ~8 tool calls per message. **The survey and org come
from the request, never from the model**: every tool is bound to them, so a
prompt cannot reach another survey.

**Read tools** (safe, run freely):

- `get_pipeline`: sources, schedule, last run.
- `list_runs` / `get_run`: status, steps, warnings, diff.
- `query_snapshots`: KPI values by kpi/level/place/period/run (the history).
- `aggregate`: wraps `POST /kpi/aggregate` for a column not in the KPI set
  (respects `kpi/aggregation.py`).
- `find_indicator`: search over indicator/column descriptions (RAG, §9.3) to
  turn "institutional deliveries" into the real column/KPI key.
- `find_source`: search the source registry (`seed_sources.json` + known
  hosts) for a requested dataset.

**Propose tools** (create a pending action; change nothing):

- `propose_add_source`: a validated `FetchRequest` or website source, after a
  **sample test** (see below) whose preview is attached.
- `propose_remove_source`, `propose_schedule_change`, `propose_run_now`.

On approve, code (not the model) applies the change, bumps the pipeline
version, and logs who approved.

**Sample test for a new source:** must not touch the survey's real rows. For
websites, the existing scan + staging already does this. For API/file sources a
dry-run fetch is needed that returns a preview frame without persisting
(Census: one state; HMIS: `max_files_per_chunk=1`; CSV: first N rows). This
dry-run path does not exist today and is part of the work.

**Answers with numbers:** the model must take every number from a tool result.
The same number guard as §8 runs on chat replies; a reply that fails it is
regenerated once, then answered with the tool result shown as a table.

### 9.3 RAG

What is retrieved, and why:

- **Indicator catalogue**: HMIS indicator labels (`hmis_indicators.tsv`),
  Census column names, the 227 template indicators, the 28 cards, website table
  indicators. Users don't speak in column names; this maps their words to
  real keys.
- **Run summaries and reports**: so "why did the March report flag Bihar?"
  finds the right run.
- **Source registry**: for `find_source`.

Stored in pgvector, embedded with a Hugging Face model run locally. Every row
carries `partner_id` and `survey_id` (catalogue rows shared across partners carry
none); every query filters by them. pgvector needs Postgres; the SQLite dev
setup falls back to keyword + difflib matching (already used in
`merging/semantic.py`).

### 9.4 Conversations

Stored (new table) per org/user/survey; the last N turns plus a short running
summary go into each request. Personal details are not expected in this ETL
data (public aggregates), but the same redaction hook planned for survey data
is applied to user messages before they go to the model.

## 10. Partners (white-label)

White-label clients are **partners**, all on one shared deployment. Partners
live in a separate partners table (owned outside this design, not created
here); our tables only reference it. For this part:

- Every new table carries a nullable, indexed `partner_id` (integer, no
  foreign key until the partners table exists here); every pipeline, run,
  snapshot, conversation and vector row is filtered by it. Rows with no
  partner (`NULL`) are matched only by requests with no partner.
- The portal passes `partner_id` and `user_id` on every agent/pipeline call;
  the backend trusts the portal (as it already does for `survey_id`).
- Shared reference data (crosswalk, indicator catalogue, source registry) has
  no `partner_id`; RAG catalogue rows with `partner_id` NULL are shared.
- No separate tables per partner: the same tables hold every partner's rows.

Note: `dashboard_master` is one table shared by all surveys (and has a 1,400
column cap). That's existing behaviour, filtered by `survey_id`; this design
doesn't change it.

## 11. API for the portal team

Generic across workflow types (`type=etl_refresh` now; `monitoring` etc.
later). Every call carries `partner_id` (query or body).

| Endpoint | Purpose |
|---|---|
| `POST /workflows/etl_refresh/adopt` | Draft an ETL workflow from a survey's past jobs |
| `GET /workflows?survey_id=&type=` | Find a survey's workflows |
| `GET /workflows/{id}`, `PUT /workflows/{id}` | Read / save (approve) a workflow's config and schedule |
| `POST /workflows/{id}/run` | Run now (202 + job id) |
| `GET /workflows/{id}/runs`, `GET /workflows/runs/{run_id}` | Run history, steps, warnings, diff |
| `GET /workflows/runs/{run_id}/report.pdf` | The report |
| `GET /workflows/{id}/snapshots` | Metric history (for "trend since refresh" views) |
| `GET /notifications?partner_id=&user_id=` | Run finished / failed / needs review (later: monitoring alerts) |
| `POST /agent/chat` | Chat |
| `POST /agent/actions/{id}/approve` / `reject` | Apply or drop a proposed change |

## 12. The model client

`app/llm/`: one small client for an OpenAI-compatible Chat Completions
endpoint (Bedrock's gpt-oss-120b), settings `PLATFORM_LLM_BASE_URL`,
`PLATFORM_LLM_MODEL`, credentials via the standard AWS chain or an API key.

Measured on 2026-11-23 with `check_llm.py` against
`https://bedrock-mantle.ap-south-1.api.aws/v1`, model `openai.gpt-oss-120b`,
using a standard Bedrock API key (`ABSK…`): chat, `reasoning_effort`,
streaming and tool calling (call → tool result → answer using it) all work,
in roughly 0.3–1.5 s per call. **Do not use `response_format`.** Both
`json_schema` (strict) and `json_object` were accepted but often returned
broken JSON (a stray `{"` prepended) in 5 of 7 tries, while a plain prompt
("reply with JSON only, no markdown") returned clean JSON 4 of 4 times, once
wrapped in ``` fences. So: ask for JSON in the prompt, strip fences, validate
with Pydantic, retry once on failure. Every call logged (tokens, latency, purpose)
for cost tracking. If the model is unavailable: scheduled runs and reports
still complete (fallback summary); chat returns a clear "assistant
unavailable".

## 13. Build order

Each phase is useful on its own:

1. **Pipelines + runner**: tables, adopt-from-history, run now, run/step
   records, failure rules. (No model needed.)
2. **Scheduler + checks + snapshots + diff.**
3. **Report** (with code-built summary first, model summary added after).
4. **Chat, read-only**: Q&A over runs, snapshots, aggregate; RAG over the
   indicator catalogue.
5. **Chat actions**: propose/approve; add source with dry-run sample test.

## 14. Testing

- pytest against the throwaway DB (existing `conftest.py` pattern); connectors
  and the model mocked.
- Runner: success, one source failing, merge failing, restart mid-run, website
  table no longer matching.
- Number guard: unit tests with planted wrong numbers.
- Chat: a set of ~30 real questions per phase with the expected tool calls and
  facts, run against the real model before each release (a few rupees per run).

## 15. Built to take survey creation and monitoring later

User requirement (2026-11-23): plan so survey creation and monitoring join the
**same agent** later without rework. So part 1 builds two generic engines and
the ETL flow is their first user. Nothing in either engine names ETL.

### 15.1 Agent core: capabilities

- A **capability** is a plug-in for the chat agent: a name and one-line
  description (used for routing), its **tools** (each: name, JSON schema,
  handler, kind `read` or `propose`), its **action handlers** (apply an approved
  pending action of a given `action_type`), an optional **context block** for
  the system prompt, and its RAG collections.
- A **registry** lists capabilities. Part 1 registers `etl`. Later: `survey`
  (draft / ask-back / publish a questionnaire, calling the Nimbli survey app)
  and `monitoring` (field progress, alerts). Adding one = a new folder under
  `agent/capabilities/` + one registry line.
- **Routing:** with one capability, all its tools go to the model. With
  several, a first cheap call (reasoning `low`) picks the capability(ies) for
  the message, and only their tools are loaded, so the tool list stays small.
  The hook exists from part 1; the routing call switches on when a second
  capability is registered.
- **Scope** (`partner_id`, `user_id`, optional `survey_id`, free-form extras) comes
  from the request and is bound into every tool call. `survey_id` is optional
  because survey creation starts before a survey exists.
- **Generic reply shape** from part 1: `text`, `sources`, `pending_action`,
  and `needs_input` (a list of missing fields with labels and allowed values).
  ETL barely uses `needs_input`; survey creation's "ask back when information
  is missing" needs it, and the portal can render it as a small form.
- **Pending actions, conversations, number guard, LLM client, RAG store** are
  shared by all capabilities.

### 15.2 Workflow engine: types and steps

- A **workflow** row: `type`, `partner_id`, `survey_id` (nullable), `config`
  (JSON, validated by the type's Pydantic model), `schedule`, `next_run_at`,
  `enabled`, `version`.
- A **workflow type** registers: its config model, its ordered **steps**
  (functions taking a run context and returning a step result), each step's
  failure policy (`stop` or `continue_partial`), and optional report sections.
- **Runs, step records, scheduler, its own worker pool, snapshots, checks,
  notifications and the PDF report builder are generic.**
- **Snapshots** are generic metrics: `metric_key, group_level, group_key,
  period, value, unit, source, flags`. ETL stores KPIs by
  india/state/district; monitoring can store e.g. completed interviews by
  enumerator/day in the same table.
- **Checks** are generic threshold rules over a run's snapshots vs the previous
  run (`drop_pct`, `jump_pct`, `missing`, `new_period`); monitoring's alerts
  reuse them.
- Part 1 registers `etl_refresh`. Later: `monitoring` (scheduled, same
  engine), and survey publishing can be a short unscheduled workflow if it
  needs step records.

### 15.3 Layout

```
app/llm/                     client, JSON helper, number guard
app/modules/workflows/       engine: models, registry, runner, scheduler,
                             snapshots, checks, notifications, report builder, router
app/modules/workflows/etl/   ETL refresh type: config, steps, adopt, diff, report sections
app/modules/agent/           core: scope, registry, loop, actions, conversations, rag, router
app/modules/agent/capabilities/etl/   tools, action handlers, prompt
```

## 16. Working answers to open questions (to confirm with the portal team)

The user asked to proceed without settling these; these are the assumptions
the plan builds on. None of them blocks the backend work.

1. **Does the portal's dashboard pick up a scheduled refresh?** Assumed: the
   portal reads `dashboard_master` for the survey (rows are replaced per survey
   on every merge, so it sees fresh data). As insurance, each run records its
   merge dataset id and `GET /workflows/{id}` returns `current_merge_dataset_id`
   for a portal that tracks merges by id. Portal-team confirmation needed
   before launch.
2. **Must report/chat numbers match the dashboard screen?** Assumed: snapshots
   are stored **per period** (never summed across periods), and headlines use
   the **latest single period**, the same slice the portal shows by default. We
   don't copy the portal's formulas; the snapshot endpoint is offered so the
   portal can read our values later and have one source of numbers.
3. **Shared server or one deployment per client?** Decided (user,
   2026-11-23): one shared deployment. A separate partners table exists
   elsewhere; new tables carry `partner_id` and are filtered by it (§10).
   Adding `partner_id` to the existing layer tables is out of scope; they
   stay scoped by `survey_id`.

## 17. Left to the builder

- Table and column names, exact module layout.
- Whether the HMIS branch fetches reuse `_run_hmis_crawl_job`'s planning code
  or a refactor of it.
- How the dry-run fetch is wired into each connector.
- Which Hugging Face embedding model (must handle Hindi + English labels;
  small enough to run on the app server).
- Migrations: generate with `alembic revision --autogenerate`; the user applies
  them by hand.
