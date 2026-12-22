# Nimbli ETL platform: handover guide

Written 21 December 2026, at handover. It covers everything built in this repository from 3 November to 17 December 2026: what each part does, why it was built, how it works, where AI is used, the decisions behind it, and what is still open.

---

## Contents

1. [How to use this guide](#1-how-to-use-this-guide)
2. [What the platform is](#2-what-the-platform-is)
3. [The repository and its branches](#3-the-repository-and-its-branches)
4. [Running it on your machine](#4-running-it-on-your-machine)
5. [The core design (read this before anything else)](#5-the-core-design-read-this-before-anything-else)
6. [Official sources: Census, HMIS, data.gov.in and generic links](#6-official-sources-census-hmis-datagovin-and-generic-links)
7. [Geography: districts, ids and name matching](#7-geography-districts-ids-and-name-matching)
8. [Website tab: reading any web page](#8-website-tab-reading-any-web-page)
9. [Live dashboard sources (ABDM, NHA, meghealth)](#9-live-dashboard-sources-abdm-nha-meghealth)
10. [File uploads](#10-file-uploads)
11. [Merging and the merged tables](#11-merging-and-the-merged-tables)
12. [KPIs](#12-kpis)
13. [The dynamic Dashboard](#13-the-dynamic-dashboard)
14. [PDF reports, designs and Hindi](#14-pdf-reports-designs-and-hindi)
15. [Predictive estimates ("Looking ahead")](#15-predictive-estimates-looking-ahead)
16. [Auto refresh (workflows)](#16-auto-refresh-workflows)
17. [Nima, the assistant](#17-nima-the-assistant)
18. [Gemini AI data and the data quality score](#18-gemini-ai-data-and-the-data-quality-score)
19. [Authentication and access](#19-authentication-and-access)
20. [Where AI is used: the complete list](#20-where-ai-is-used-the-complete-list)
21. [Database and migrations](#21-database-and-migrations)
22. [Testing](#22-testing)
23. [Deployment and servers](#23-deployment-and-servers)
24. [Decisions log](#24-decisions-log)
25. [Known gaps, open items and traps](#25-known-gaps-open-items-and-traps)
26. [Where to find the other documents](#26-where-to-find-the-other-documents)
27. [Glossary](#27-glossary)
28. [Sector insights](#28-sector-insights)

---

## 1. How to use this guide

This guide is for the developer who takes over the backend. It explains the "why" and the "how" in plain words. It does not repeat the code.

- **Read sections 2, 5 and 7 first.** They explain the ideas every other part depends on: surveys, the raw → clean → master layers, the merged table and district ids.
- **Then read the section for the feature you are working on.** Each feature section has the same parts: what it is, why it was built, how it works, where AI is used, decisions, and limits.
- **Section 20 lists every place AI is used**, in one table, with what the AI is allowed to do and how its answers are checked.
- **Section 25 lists the traps.** Read it before you change anything that touches numbers.

Three other documents sit beside this one and are kept up to date with the code:

| Document | What it is for |
| --- | --- |
| `CLAUDE.md` (backend folder) | A dense technical map of every module, written for AI coding assistants but readable by people. When this guide and the code disagree, trust the code, then `CLAUDE.md`. |
| `docs/frontend-guide.md` | The contract for the Laravel portal team: every endpoint the portal calls, with real request and reply examples. |
| `docs/dashboard-frontend-guide.md` | How the portal draws the dynamic Dashboard (charts, maps, filters). |

Each feature also has a design document ("spec") and a build plan in `docs/superpowers/specs/` and `docs/superpowers/plans/`. Section 26 lists them.

**A note on how this project was built.** Almost all of this code was written with an AI coding assistant (Claude Code), steered by the developer. Each feature followed the same path: a design spec agreed with the developer, a step-by-step build plan, test-first building, then a fresh review. That is why every feature has a spec and a plan, and why there are over 2,000 tests. It also means the specs record decisions in detail: when you wonder why something is the way it is, the spec usually says.

---

## 2. What the platform is

Nimbli is a research portal run by Sambodhi. People create a **survey** (a project) and attach data sources to it: government statistics, web pages, uploaded files. The portal then shows a dashboard, KPIs, PDF reports and a chat assistant for that survey.

The portal has two parts:

- **The Laravel portal** (PHP, built by another team). It draws every screen, handles login and decides who may see which survey. Its code is not in this repository.
- **This backend** (Python, FastAPI). It fetches data, cleans it, joins sources together, works out every number, and builds the dashboard, reports, estimates and assistant answers. The portal calls it; people never call it directly.

The live portal is at research.nimbli.ai. The backend is served behind it under the address prefix `/etl`.

### The journey of a survey's data

1. **Fetch.** An admin adds sources to a survey: Census 2011, HMIS (the Health Ministry's monthly reports), a web page, a live government dashboard, or uploaded files.
2. **Clean.** Each source is cleaned: column names tidied, numbers read correctly, place names matched to official districts.
3. **Master.** The cleaned data is reduced to one clean, matched row per place and period.
4. **Merge.** All the survey's sources are joined on district (and year), into one merged table.
5. **Use.** The merged table feeds the Dashboard, KPIs, PDF reports, predictive estimates and Nima, the assistant.
6. **Refresh.** An Auto refresh workflow can repeat steps 1–4 on a schedule, so the dashboard stays current.

### The one rule that runs through everything: AI never makes a number

The platform uses AI in many places (section 20). In every one of them, **the AI may read names, choose among options, suggest labels or write sentences, but it never produces a number anyone relies on.** Every number is computed by ordinary code from stored data. Where an AI writes text that contains numbers (Nima's answers, the report summary), a "number guard" checks each number against the data it was given, and the text is thrown away if a number does not match.

This rule came from the client and the CEO, and was argued at length. Do not relax it.

### The main things built, by date

| When | What |
| --- | --- |
| 3–4 Nov 2026 | Project start; Website tab (read any web page, including JavaScript pages in a headless browser) |
| 5–12 Nov | Website data gets raw / clean / master layers and joins the merge; scraper made to get past most blocks |
| 23–25 Nov | Auto refresh workflows; Nima, the assistant; live dashboard sources (ABDM, NHA) |
| 30 Nov–1 Dec | Nima rebuilt on LangGraph; Tableau and Power BI dashboards; state reports |
| 2–3 Dec | Dynamic Dashboard (backend decides every chart and finding); insight-first PDF reports with four designs |
| 4–9 Dec | Hindi reports; data quality score; Nima "query mode"; KPI suggestions; design previews |
| 11–14 Dec | Merged tables moved to one "figures bundle" column; file uploads |
| 15 Dec | Predictive estimates with the Chronos model; "Save without forms" |
| 16 Dec | Authentication: every call must carry a note signed by Laravel |
| 17 Dec | KPI page follows each survey's own data; template matching; Compute Indicators |

---

## 3. The repository and its branches

### Two projects in one repository

- **`platform/backend/`** is the active codebase. Almost all work happens here.
- **The repository root** holds an older standalone ETL script (`run_pipeline.py`). It imports an `etl/` package that was never committed, so it cannot run. Its virtual environment `venv/` at the root has only that script's packages. Two pieces were carried over from it into the backend: the state name aliases and the data.gov.in connector. You can ignore the root otherwise.
- `platform/README.md` is the original long design document. Parts of its endpoint table are out of date (see `CLAUDE.md`, "Stale parts").

### Inside `platform/backend/`

| Folder or file | What it holds |
| --- | --- |
| `app/main.py` | Builds the web app. Nothing else. |
| `app/modules/<section>/` | One folder per feature. Each has a router (the web addresses), a service (the logic) and schemas (the shapes of requests and replies). |
| `app/routes/__init__.py` | Joins all routers. **Order matters** (see section 25). |
| `app/models/` | Database table definitions. |
| `app/core/` | Settings, logging, S3 client, authentication, partner default. |
| `app/llm/` | The one gateway to the AI model, plus the number guard. |
| `app/constants/` | Fixed reference data: district master list, HMIS indicator names, KPI catalogue, indicator dictionary, district map shapes. |
| `alembic/` | Database migrations. |
| `scripts/` | One-off and maintenance tools (section 23). |
| `tests/` | Over 2,000 automated tests. |
| `docs/` | Guides, specs, plans, test reports. |
| `data/` | Local database, downloads, staging folders, exports, the forecast model. Not committed. |
| `venv/` | The main Python environment (on this machine it is `venv`, not `.venv` as `CLAUDE.md` says). |
| `venv-forecast/` | A separate Python environment only for the forecasting model. |

Standalone scripts at the top of the backend folder (`extract.py`, `fetch_census_by_state.py`, `build_census_levels.py`, `rebuild_hmis_raw.py`, `migrate_sqlite_to_postgres.py`) are older tools from before the server existed. `CLAUDE.md` describes each in one line.

Other files at the top: `API_TESTING.md` (older manual testing notes), `CODE_MAP.html` (an early visual map of the code), `context_server_architecture_whitelabel_also.md` (a saved conversation about how to white-label Nimbli for partners on one EC2 server; planning only, nothing built), `dash_id.txt` (empty, can be deleted).

### Branches

The remote is `github.com/kaushalgaurav/etl-webscraping`.

| Branch | Role |
| --- | --- |
| `main` | What is released. Production releases are merged into it through pull requests (the latest is PR #8, `release/prod-17-dec-2026`). |
| `test_main` | The development branch. It also carries a **local test portal** (see below) that must never reach production. |
| `release/prod-09-dec-2026`, `release/prod-17-dec-2026`, `release/2026-12-03` | Release branches cut for each production deploy. |
| `feat/…`, `feature/…`, `fix/…` | Feature branches, all merged. Kept for history. |
| `backup/etl-agent-before-rewrite` | A backup taken before a history rewrite on 30 Nov (see below). |

**How a release was made:** create a new branch off `main`, cherry-pick the wanted commits from `test_main` (never the test portal commits), open a pull request into `main`. The test portal commits are labelled "(test_main only)" in their messages so they are easy to skip.

**The local test portal.** A plain HTML page at `/ui`, used to try features locally before the real portal team builds them. It lives in `app/local_ui.py`, `app/main_local.py` and `app/static/ui/`, and only runs when `LOCAL_UI=1`. It exists only on `test_main`. Several of its commits were reverted on `main` on 9 Dec because they had slipped in. It is not the product; the Laravel portal is.

**Commit history notes.** On 30 Nov the history of `feature/etl-agent` was rewritten twice: once to remove the test portal, and once to remove "Co-Authored-By Claude" lines (the developer pushes work under their own name). The pre-rewrite copy is `backup/etl-agent-before-rewrite`.

---

## 4. Running it on your machine

### First setup

1. Create the Python environment in `platform/backend/` and install `requirements.txt`. Add `requirements-dev.txt` for tests.
2. Install the headless browser: Playwright's Chromium (about 300–400 MB of disk). Without it, the Website tab still works for plain pages but reports "browser unavailable" for JavaScript pages, and PDF reports fall back to a simple layout.
3. Copy `.env.example` to `.env` and fill it in (below).
4. Apply the database migrations yourself (section 21).
5. Start the server with uvicorn on port 8000. The interactive API docs are at `/docs`.

Optional extras:

- **Forecasting**: a second environment `venv-forecast` with Python 3.12 and `requirements-forecast.txt`, then `scripts/forecast_setup.py` to download the model. Section 15.
- **Better assistant search**: `requirements-rag.txt` (sentence-transformers) and Postgres with the `vector` extension. Without them, search falls back to keyword matching. Note that this package clashes with the forecasting packages, which is one reason forecasting has its own environment.

### Settings you must know

All settings come from environment variables or `.env`. Most start with `PLATFORM_`. The few that do not: `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_RPM`, `SARVAM_API_KEY`, `SARVAM_BASE_URL`, `SARVAM_RPM`, `GOOGLE_TRANSLATE_API_KEY`, `GOOGLE_TRANSLATE_RPM`, and the AWS names shared with Laravel (`AWS_BUCKET`, `AWS_DEFAULT_REGION`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`).

| Setting | What it does | Default |
| --- | --- | --- |
| `PLATFORM_DATABASE_URL` | The database. Unset = a SQLite file at `data/warehouse/platform.db`. Production uses Postgres. | SQLite |
| `PLATFORM_AUTH_MODE` | `off`, `report` or `enforce`. **A local `.env` must say `off`**, or every call is refused. Section 19. | `enforce` |
| `PLATFORM_AUTH_PUBLIC_KEYS` | The public half of Laravel's signing key. | empty |
| `PLATFORM_API_DOCS` | `false` hides `/docs` on the server. | `true` |
| `PLATFORM_LLM_API_KEY` (or `AWS_BEARER_TOKEN_BEDROCK`) | The key for the AI model on AWS Bedrock. Use a **long-term** key (starts `ABSK`); short-term keys die within 12 hours. | none |
| `PLATFORM_LLM_BASE_URL`, `PLATFORM_LLM_MODEL` | Bedrock Mantle in Mumbai, model `openai.gpt-oss-120b`. | set |
| `PLATFORM_AGENT_DATA_TOOLS` | How Nima reads data: `lookups` or `query`. **Production runs `query`.** Section 17. | `lookups` |
| `PLATFORM_LLM_USER_DAILY_MESSAGES`, `PLATFORM_LLM_DAILY_TOKENS` | Daily caps on Nima: 100 questions per person, 5 million tokens for the whole server. | 100 / 5M |
| `AWS_BUCKET` and the AWS keys | S3 for PDF reports, design previews and uploads. Empty = local folders. | empty |
| `GOOGLE_TRANSLATE_API_KEY` / `SARVAM_API_KEY` | Hindi reports. Google is used when set; Sarvam otherwise; neither = English only. | none |
| `PLATFORM_FORECAST_PYTHON` | Full path to the forecast environment's Python. Empty = no estimates. | empty |
| `PLATFORM_WORKFLOW_SCHEDULER_ENABLED` | Turns the Auto refresh scheduler on or off. | `true` |
| `PLATFORM_DELETE_SOURCE_FILES_AFTER_INGEST` | Deletes downloaded files after reading them. | `true` |
| `DATA_GOV_IN_API_KEY` | Needed for data.gov.in sources. The public sample key is rate-limited almost at once. | none |
| `GEMINI_API_KEY` | Only for the separate Gemini AI data feature (section 18). | none |
| `PLATFORM_LOG_LEVEL` | Terminal log detail. | `INFO` |

`ANTHROPIC_API_KEY` and `CLAUDE_MODEL` still exist in the settings file but **nothing uses them any more**. The KPI features used Claude at first and were moved to the same gpt-oss model as Nima on 9 Dec.

The full list of settings, with comments, is in `app/core/config.py` and `.env.example`.

### Things that will surprise you locally

- **Editing a Python file restarts the server** when it runs with `--reload`. A restart marks every running job as failed ("Interrupted: the server restarted"). Finish code edits before starting long jobs (website searches, saves, reports).
- **Do not start a second server on the same database.** On startup each server marks every running or queued job as failed, marks workflow runs interrupted, and starts its own Auto refresh scheduler (so scheduled runs happen twice). If you must, check nothing is running and start it with the scheduler turned off and without `--reload`.
- **The assistant answers "unavailable" (503)** almost always because the Bedrock key expired. Test one model call before debugging code.
- **The app does not migrate the database on startup.** A missing migration shows up as errors or warnings from the feature that needs it. Some features fall back quietly (for example the Dashboard uses defaults if its settings tables are missing); the job tables are required, and the server will not start without migration `b7e2d4a9c163`.
- **District ids are checked at startup.** If two districts in the master list ever get the same id, the server refuses to start. Section 7.

---

## 5. The core design (read this before anything else)

### Surveys tie everything together

A **survey** is the project a portal user creates. Its number, `survey_id`, is stamped on every row of data fetched for it. Sources fetched under the same survey describe the same places, so they can be joined.

Re-fetching a source under the same survey **replaces** that survey's rows for that source. Fetching under a new survey adds a separate set. Most "why did my data disappear" questions come from this rule.

### Every source passes through three layers

| Layer | What it holds | Why |
| --- | --- | --- |
| **raw** | Exactly what was fetched, as found. | So nothing is lost and a Clean can always be redone. |
| **clean** | Tidied: column names, numbers read, place names matched to official districts. | So the data is usable. The admin can re-run Clean with different options. |
| **master** | Only matched, usable rows: one per place (and period). | So the merge joins clean, unique rows and never multiplies them. |

The merge always uses **master**, never raw or clean. Joining raw or clean would repeat rows.

### Two ways of storing data

This is the single most important thing to understand in the backend.

1. **One table per dataset (`ds_<id>`).** The older generic connectors (a REST API link, a CSV/Excel link, an HTML table link, data.gov.in) write each fetch into its own new table. Each stage (raw, clean, master) creates a new dataset record that points back at its inputs, with notes as an audit trail.
2. **Shared layer tables, one per stage, holding many fetches stacked together.** This is what the main sources use:
   - `census_raw`, `census_clean`, `census_master`: one wide row per place. Census has several levels (state, district, subdistrict, village/town, ward); columns that don't apply to a level are empty.
   - `hmis_raw`, `hmis_clean`, `hmis_master`: one row per place per reporting window, indicators as columns.
   - `web_raw`, `web_clean`, `web_master`: Website tables and live feeds, one value per row.
   - `upload_raw`, `upload_clean`, `upload_master`: uploaded files, one value per row.
   - `gemini_*`: the Gemini AI data feature, kept fully apart (section 18).
   - `dashboard_master` and `dashboard_state`: the merged result (section 11).

Every layer row carries `survey_id`, `_dataset_id` (which fetch it came from) and `_ingested_at`. The dataset record (`datasets` table) stays the unit of "where did this come from".

**Why two models:** the per-dataset tables came first and suit one-off links. Census and HMIS are fetched in many pieces (per state, per report, per year) for many surveys, and one table per piece would mean thousands of tables. Stacking them in shared layer tables keeps the database manageable and lets the merge read one table per source.

### Website and upload tables use a different id style

Every table of the Website flow (`scrape_*`, `web_*`) and the upload flow (`upload_*`) has a numeric id for the database and a random `external_id` (UUID). **Only the `external_id` ever leaves the database**: in addresses, job details and folder names. This was the developer's decision on 5 Nov, so that ids cannot be guessed. Census and HMIS tables do not have this.

### Long work never runs inside a request

Fetches, crawls, cleans, merges, reports and AI jobs can take minutes. A request that starts one gets back "202 Accepted" with a **job id** at once; the portal then asks `GET /jobs/{id}` until the job ends.

- Jobs run on a pool of **2 workers**. This is fixed in code (a `job_workers` setting exists but is never read). The cap also protects government servers from too many requests at once.
- **PDF reports** have their own single worker, and **forecasts** have their own single worker, so a long report or forecast never blocks fetches.
- **Auto refresh runs** have their own single worker too.
- Each job opens its own database connection.
- An HMIS crawl creates one child job per branch of the HMIS file tree; the parent records them as "children".
- On startup, jobs left running by a restart are marked failed.

The job types are: `fetch`, `source_run`, `source_run_all`, `hmis_crawl`, `merge`, `merge_clean`, `scrape_scan`, `scrape_import`, `upload_read`, `upload_import`, `state_reports`, `dashboard_prepare`, `dashboard_forecast`, `kpi_generate`, `kpi_prompt`, `kpi_suggest`, `kpi_template_match`.

### How the code is laid out

Every web address lives in a feature folder under `app/modules/`. `app/main.py` only assembles the app. The order in which routers are joined matters in one known place: the merge router (with fixed addresses like `/datasets/merge`) must come before the datasets router (`/datasets/{id}`), or the word "merge" is read as a dataset id.

The warehouse screens (Clean, master, quality, export) use one generic address pattern, `/warehouse/{connector}/…`. Each connector (`census`, `hmis`, `web`, `upload`) supplies the same set of functions. To add a new warehouse source, follow that pattern and register it in the warehouse router.

Logging is set up in one place (`app/core/log.py`); every module's messages appear in the server terminal.

---

## 6. Official sources: Census, HMIS, data.gov.in and generic links

### How a fetch is routed

`POST /ingest/fetch` takes an address and decides what to do by its host:

- **censusindia.gov.in** goes to the Census connector.
- **hmis.mohfw.gov.in** goes to the HMIS crawler.
- **Anything else** goes to a generic connector and gets its own `ds_<id>` table plus a cleaned copy.

For generic links, a detector picks the connector in a fixed order: an official API first, then a downloadable file, then raw JSON, then an HTML table, then a JavaScript page. A page that links to a CSV counts as a file source. The API, file and HTML code paths share nothing on purpose, so a fix to one cannot break another. The JavaScript-page connector in this path is a stub that raises an error; JavaScript pages are handled by the Website tab instead (section 8).

**Sources** are rows in the `sources` table, filled at startup from `modules/sources/seed_sources.json`. Adding a standard source means adding a JSON entry, not code.

### Census 2011

- Pulled from the Census India data API, by state and level (district, subdistrict, village/town, ward).
- Data is streamed in chunks straight into `census_raw`, and the full cleaning pass is skipped at fetch time, to keep memory flat. Census tables are large.
- The Census API has **no state level**. State and India rows are made by adding up districts (`build_census_levels.py`), and checked against the known national total of 1,210,854,977.
- Census is fetched **once**: it does not change, so Auto refresh never re-fetches it.

### HMIS (Health Management Information System)

- The Health Ministry publishes monthly reports as a file tree on hmis.mohfw.gov.in, by report type, year and period.
- The crawler walks that tree. Each branch becomes its own child job.
- The `.xls` files there are **really HTML tables** with an Excel name. The reader parses them as HTML.
- Each report is read "long" (one value per row) and folded back "wide" (one row per place per reporting window, indicators as columns).
- HMIS prose labels ("Number of home deliveries attended by…") are turned into short codes using `constants/hmis_indicators.tsv`, matched on a normalised label.
- HMIS periods are **cumulative** within a year (April–June, April–September and so on). Adding periods together double counts. Every surface that sums HMIS must respect this (section 12).
- The HMIS F.1 tree ends at 2019-20, and its format changed in 2017-18. This matters for estimates (section 15).
- `rebuild_hmis_raw.py` can rebuild `hmis_raw` from downloaded files, but only if `PLATFORM_DELETE_SOURCE_FILES_AFTER_INGEST=false`; by default the files are deleted after reading.

### data.gov.in

Needs a real `DATA_GOV_IN_API_KEY`. The public sample key fails with 429/502 almost immediately.

### The old upload endpoint

`POST /ingest/upload` is the first, simple upload (one file, no review). It is **deprecated**, kept only because the portal still calls it. It now caps file size while reading and cleans the file name. The new upload flow is section 10.

---

## 7. Geography: districts, ids and name matching

### Why this matters

Every source names places differently ("Purbi Champaran", "East Champaran", "Champaran East"). Sources can only be joined if each place is matched to one official district. Getting this wrong silently loses or doubles data.

### The district master

`constants/district_crosswalk.tsv` is the master list of districts, based on Census 2011. Every district has a `unique_id`, and **`unique_id` is the join key across all sources**, never a source's own code.

**Always match a district name within its state.** Names repeat across states: Aurangabad (Bihar and Maharashtra), Bilaspur (Chhattisgarh and Himachal), Balrampur (Chhattisgarh and Uttar Pradesh). Matching without the state picks the wrong one.

### How ids are built, and the 8 December fix

An id is the state code and district code written side by side as text: Kathua is state 1, district 7, so 17.

This clashed for 11 pairs. Jammu & Kashmir's district 11 (1 and 11 = "111") had the same id as Sikkim's district 1 (11 and 1 = "111"). The data of two different districts was being mixed.

The fix (8 Dec): those 11 districts now use state × 1000 + district (Sikkim's North District = 11001). **Any new district gets state × 1000 + district.** The server checks at startup that every id is unique and refuses to start otherwise.

Data saved before the fix is corrected by `scripts/fix_district_ids.py`. By default it only reports; with `--apply` it fixes clean layers, rebuilds masters and re-merges. It runs inside its own process (it does not call the web API, because only Laravel can make the signed notes the API now requires).

### Post-2011 districts

India has many districts created after 2011 (Meghalaya has 11 today; only 6 match the 2011 list). Those new districts have no Census 2011 match, so they are dropped at master. This is a known limit, not a bug. Live feeds use a looser rule to detect a one-state site (section 9).

### Column name matching

When joining sources, column names are matched by `merging/semantic.py`, without AI, in three tiers: an exact alias (score 1.0), a fuzzy match to a known name, and a raw fuzzy match capped at 0.8. Aliases live in `constants/canonical_fields.py`. To teach it a new name, add an alias to that list; do not change the code.

### Map shapes

District boundaries for maps come from DataMeet's Census 2011 shapes (CC BY 2.5 India licence), in `constants/district_shapes_2011.json`, built by `scripts/build_district_shapes.py`. They are keyed by state and district code, not by `unique_id` (because `unique_id` repeated for 11 pairs until the fix). Places without a 2011 boundary are listed as "off the map".

## 8. Website tab: reading any web page

Code: `app/modules/scraping/` (reading and saving) and `app/modules/web_warehouse/` (Clean, master). Specs: `2026-11-03-website-tab-design.md`, `2026-11-05-website-warehouse-design.md`, `2026-12-15-save-without-forms-design.md`.

### What it is

An admin pastes any web page address and presses **Search**. The backend reads the page, the files it links to, and the data the page loads behind the scenes. It lists every table it found, judges each one (keep, skip, duplicate), and the admin ticks what to keep and presses **Save**. Saved tables then go through Clean and master and can be merged like Census and HMIS.

### Why it was built

Before this, the portal could only bring in Census, HMIS and single uploaded files. Much of the data the platform needs sits on government and institutional web pages with no dedicated connector, and every new page meant new code. The goal was "paste any link, see what is usable, keep the good parts", without junk getting into the warehouse.

On 5 Nov the developer asked that saved website tables behave exactly like Census and HMIS: their own raw, clean and master layers, the same Clean button, and a tick box on the Merge screen. That is why the Website warehouse exists.

### How a Search works

A Search is a background job (`scrape_scan`) with a hard time limit (600 seconds) so one bad page cannot hold a worker.

1. **Safety check.** Only http and https. The host's address is looked up once and checked: private, local and cloud-metadata addresses are refused. This stops someone using the scraper to reach the server's own network. The check is repeated after every redirect, file download and browser request.
2. **Plain download first.** If the address is a file (CSV, Excel, PDF, Word, ZIP, JSON), it is read directly. If it is a web page, the reader takes out every table, any data embedded in the page, links to files, and the main text.
3. **Headless browser when needed.** If the page looks like an empty JavaScript shell, or the plain read found no tables, the page is opened in a real (hidden) Chrome browser. The browser waits for the page to load, scrolls to trigger lazy loading, captures every data reply the page loads (these become "feed" tables), follows paging, reads tables again from the finished page, and clicks up to 3 Export/Download buttons. The admin can force browser mode on (`always`) or off (`never`); the default is `auto`.
4. **Tabs.** Dashboards often load a tab's data only when it is clicked. The browser clicks each tab of every tab strip (at most 15), waits for the data, and reads it. Tabs are recognised only from page markup. It never clicks log out, delete, print or links to other sites, and if a click changes the page address it is undone.
5. **Files.** CSV (one table), Excel (one table per sheet; many government `.xls` files are really HTML), JSON, PDF with text (tables per page), Word (text plus tables), ZIP (one level). Scanned PDFs are listed but not read (no OCR).
6. **Judging each table.** Too few rows, one column or mostly menu words: suggest skip. Same content seen twice: keep one. State and district columns are found and the matching rate is reported ("matched 41 of 43 places"). Columns that look like phone numbers, emails or names get a "personal data" badge and are never pre-ticked.
7. **Staging.** Everything found is held in `data/scrape_staging/<scan id>/` until Save.

### Special dashboards: Tableau and Power BI

Many government dashboards (for example meghealth.in) are built with Tableau or Power BI. Their numbers are not in the page; they arrive in compressed, special formats. The browser keeps those replies and the backend decodes them:

- **Tableau**: each worksheet becomes a table, single-number cards are grouped into one "(figures)" table. A worksheet whose values cannot be placed with certainty is dropped, never guessed.
- **Power BI** ("publish to web" reports): each visual becomes a table. Power BI sometimes sends only the first 500 rows; such a table is titled "(first N rows only)" and flagged. Fetching the rest is not built.

In both cases only what the dashboard shows when it first opens is read. Values hidden behind the dashboard's own filters are not read.

### Getting past blocks (decision of 12 Nov)

The developer's instruction was: read almost any address an admin gives; politeness rules should not block public government data. So:

- **robots.txt is ignored** by default. `PLATFORM_SCRAPE_OBEY_ROBOTS=true` turns obeying it back on.
- Requests look like a normal desktop Chrome browser, because government firewalls refuse unknown programs.
- A page refused by a firewall or challenge, or a CAPTCHA or login page with no data, is retried once in the browser.
- A "too many requests" (429) or "unavailable" (503) is retried once after the wait the site asks for (at most 30 seconds).
- File downloads send the page as the referring page, as a browser would.
- A simple report filter form (drop-downs only, nothing to type, no password, no CAPTCHA) on a page with no data is submitted once with its default choices.
- Census, HMIS and data.gov.in addresses are no longer refused.
- Requests are still spaced at 1 per second per site.

**What is reported but deliberately not defeated:** CAPTCHA solving, logging in, rotating IP addresses, and certificates that cannot be verified. These are lines the project chose not to cross.

**Certificates.** Some government sites send incomplete certificate chains. The backend checks certificates the way the operating system and browsers do (`truststore` plus certifi). On Linux, if a site forgets its middle certificate (meghealth.in does), the backend downloads it from the address in the certificate, as browsers do, once per site. Only a certificate that really signed the one below it is accepted. A genuinely broken certificate is reported as `certificate_error`. Example: rchiips.org has an expired certificate issued to another name; use www.nfhsiips.in instead.

### Browser safety

Checking addresses inside the browser is not enough, because Chrome does its own address lookups. So all browser traffic is forced through a small local filtering proxy that applies the same address check, even for localhost. Only one browser runs at a time, with a fresh profile per Search, and a watchdog kills it if it hangs.

### Save without forms (15 Dec)

**Why:** saving used to mean filling a form per table: district column, state, year, indicator column, columns to keep. A test PDF ("District wise Malaria Data 2000 to 2024 (till April)", 347 pages) showed the worst case: 347 separate tables (one per page), state and year printed once in merged cells so most rows were blank, and the year "2000" thrown away because only April–March years were accepted. The developer called it "a permanent headache".

**What changed:**

1. **Tables that run across pages are joined.** Consecutive PDF or Word pages with the same headings become one table.
2. **The server proposes every choice by rules.** District column, state (a column, the title, the file name, or the one state all districts belong to), year (a column of years, a year in the title, or years as column headings), indicator column, and figure columns. Each proposal carries its evidence ("41 of 43 values are districts").
3. **Merged cells are filled from the table's own labels.** A state label spreads over the rows whose districts belong to it. A year block ends where a district repeats. A block with no clear year is left empty and counted, never given a neighbour's year.
4. **The AI is asked only for what the rules left open** (see below).
5. **The admin sees one line per table** with the proposals, and can open the old form to change anything. A table still missing a choice blocks only itself. **The admin always presses Save.** Nothing is saved without a person.

**Years are kept as written.** `2019` stays a calendar year; `2019-20` becomes `2019-2020`; a part year stays `2024 (till April)`. Years from 1990 are accepted. Everything downstream compares only years of the same kind (2019 with 2018, never with 2018-19), and **never compares a part year**: part years are shown, labelled, and left out of changes, trends, findings, estimates and Nima's comparisons.

### Where AI is used in the Website tab

- **Proposing Save choices** (`scraping/understand_model.py`). Only after the rules, and only for tables suggested "keep" that still have open choices. One call per table, at most 20 per Search. The model sees the title, headings and 10 sample rows. **It may only name columns that exist in the table.** Every answer is re-checked by the same test the rules face (is this column really districts, states, years?); failures are dropped. Kept answers are shown as "a guess, check it". No key, an error or a timeout simply leaves the choice open. Turn off with `PLATFORM_SCRAPE_SUGGEST_CHOICES=false`.
- **Naming live feed figures** (section 9).

### Save and the Website warehouse

- **Save** (`POST /scrape/scans/{id}/import`, job `scrape_import`) is one request per Save, carrying every ticked table, because the job deletes the staging folder at the end. A second Save on the same Search is refused.
- Each ticked table becomes a **Website table**: a row in `web_tables`, its values in `web_raw` (one value per row, exactly as found), and a record card in `datasets`.
- **Only what the admin picks is kept** (owner's decision, to save storage). Unticked findings and staging files are deleted after Save; unsaved Searches expire after 24 hours. Original files are not kept, only their fingerprint.
- **Same table, another year** is added beside the old one. **Same table, same year** replaces it. "Same table" = survey + page + place on the page + year. A table whose years come from its data replaces only the years the new save holds (before 15 Dec it deleted every earlier year).
- A long table (one row per district per indicator, like NFHS files) names its indicator column, so each value is filed under its indicator. Without this, about 100 NFHS indicators once collapsed into one.
- **Clean** (`/warehouse/web/clean`) rebuilds the table, runs the Clean pop-up's options, reads Indian number formats (`1,23,456`), turns `-` and `NA` into empty, matches districts within their state, and drops "Total" rows.
- **Master** keeps only matched districts with a year. If a district appears twice for one year, the last row wins.
- A table is **mergeable** only when cleaned and holding master rows. Otherwise the Merge screen greys it out and says why. **Re-saving after Clean makes it unmergeable until cleaned again.**
- Website figures in the merge are named `web_<table name>_<indicator>`, so the same table saved for several years fills the same figure, giving one series. Two different tables with the same name and a shared indicator are refused at merge ("rename one").

### Limits and open points

- No OCR, no turning page text into rows, no crawling whole sites.
- Feeds loaded by POST are read but not paged.
- Personal data is flagged, not blocked. India's DPDP Act still applies to public data.
- The browser needs Chromium on the server: about 300–400 MB of disk and 0.5–1 GB of memory while it runs. Without it, Searches report `browser_unavailable`.
- If Chrome's sandbox cannot start (for example running as root in Docker), set `PLATFORM_SCRAPE_BROWSER_SANDBOX=false`. `PLATFORM_SCRAPE_BROWSER_ENABLED=false` turns browser mode off entirely.
- Many limits are settings (`PLATFORM_SCRAPE_*`): time per Search 600 s, 100 files, 100 MB per file, 500 MB per Search, 120 s in the browser, 100 data feeds kept.
- The design specs for this feature still describe some older choices (1,400-column guard, financial years only, phase 1 saving into `ds_` tables). Those were replaced; trust this guide and `CLAUDE.md`.

## 9. Live dashboard sources (ABDM, NHA, meghealth)

Code: `app/modules/live_feeds/`, plus the Website tab and Website warehouse. Spec: `2026-11-25-live-dashboard-sources-design.md`.

### What it is

Some government sites are live dashboards: charts filled from data feeds that change daily. The client gave two to start with, ABDM (dashboard.abdm.gov.in) and NHA PM-JAY (dashboard.nha.gov.in), and later meghealth.in (Meghalaya). The admin pastes the dashboard address into the Website tab like any page. The backend learns how each chart's data is requested, and then **replays those requests directly** on every refresh, without opening a browser.

### Why it was built this way

The client wanted an automated dashboard built from these sites. The developer wanted a **generic** flow that a functional team can run alone ("no or rare developer"), at the finest level each site offers (district where possible, state otherwise).

The normal Website flow failed on these sites: there are no HTML tables; figures are running totals with no year; ABDM shows districts only after a state is picked; NHA's feeds need a token the page fetches first; and the old merge only joined district + year rows.

Three options were weighed:

- **A.** Re-open the page in a browser on every refresh, clicking the state picker. Works, but slow (about 37 page states for ABDM), heavy, and breaks when the layout changes.
- **B. Chosen.** Learn each feed once at Search time, then call it directly with plain, paced web requests.
- **C.** B plus the AI interpreting feeds. Deferred.

Decision (developer, 25 Nov): **B, with an automatic fallback to A** when direct calls fail. The functional user never has to choose.

### How it works

1. **Learning.** During a browser Search, each data feed's request is recorded: address, method, request body and a safe list of headers. **Cookies are never stored.** An `authorization` header is recorded only as "needs a token", never its value. A site's fixed settings headers are kept (meghealth.in needs two, or it answers 404), but never anything that looks like a key, token or session.
2. **State drill-down from the request, not by clicking.** A request field named like `state_code` is a candidate. It is tested by replaying for Bihar (code 10): it counts only if at least 80% of the reply's places are Bihar districts. Census 2011 state codes are then used to loop over states.
3. **Token step.** If a feed needs a token that an earlier call returned (NHA's token is the whole reply of an anonymous call), that earlier call is stored and replayed first. **Only anonymous tokens** that the page fetches for every visitor are allowed; nothing a person typed.
4. **Verify before offering.** Each feed is replayed once over plain HTTP. If it matches what the browser saw, it is marked "replay by HTTP"; otherwise "replay by browser".
5. **The learned template is stored on the server and never returned by any API.**
6. **Detection.** If at least 80% of the place values are state names, it is a state feed; if 80% are districts of the looped state, a district feed. Rows like "Not Yet Updated", "Total" or "Others" are dropped and counted in a warning. Fields that are numbers in at least 80% of rows are figures. Each figure is classed as a **count** (whole numbers, no rate words), a **rate** (%, rate, ratio, per 1,000, or decimals within 0–100) or unknown. **Only counts are ever added up.**
7. **Time.** A feed with no year is "as of" the moment it was fetched; its year is the financial year containing that date. Year is never asked for a live feed.
8. **One-state sites.** A feed whose places are mostly one state's districts (at least half, and at least 3 matched, because post-2011 districts cannot match) is a district feed of that state, with no drill-down. This handles meghealth.in.
9. **Districts listed in parts.** Some feeds list a 2011 district in parts ("Jaipur" and "Jaipur (Gramin)"). A count becomes their sum; a rate uses the part named as the district itself. Before this fix (9 Dec), Jaipur's card showed 131 instead of 1,408,810.

### Naming the figures

Feeds use field names like `value3` or long hexadecimal ids. Names are found in two steps:

1. **From the page, without AI.** A count figure whose total over all places is within 2% of a number printed on the page ("Overall 98,97,53,978") takes that card's title.
2. **AI for the rest.** Figures still unnamed are given to the model with the page's chart titles and column labels. **The model may only pick, by number, among those existing titles.** It never writes a title of its own. Its picks are marked as guesses for the admin to check at Save. Any guessed name that is a place, a code, a period, or shared by two figures of one feed is dropped. Figures still unnamed get their field name in plain words. Turn off with `PLATFORM_SCRAPE_SUGGEST_NAMES=false`.

A feed whose figures are all distinct small whole numbers is the site's state drop-down list; it is flagged and suggested skip.

**Renaming.** `PATCH /warehouse/web/tables/{id}` renames a table, its figures and their kinds. All stored layers are renamed at once; the merged table picks up the new names at the next merge.

### Saving and storing

- **Saving a feed needs no pickers.** It becomes a Website table of kind "feed", with its template and figure names.
- **Each Save or refresh appends a dated snapshot.** Nothing is replaced, and snapshots are kept forever (no pruning yet). The current value is the latest snapshot.
- **Both levels are stored** when a site has both. A state figure is **always the site's own number**, never a sum of its districts (the dropped "Not Yet Updated" rows would make a sum too small).

### Merging

- **District values** go into the merged table as Website figures, by district and financial year. Each year takes the latest snapshot within that year.
- **State values never go into the district merged table**, because copying a state value onto each district and adding them up would multiply it (Bihar × 38). They go to a separate table, **`dashboard_state`**: one row per state per year, with the site's own state figures.
- A survey with only state-level sources skips the district merge instead of failing.
- An India total from state values is "the sum of states", for counts only. Rates are never added across states.

### Refresh

Feed tables are refreshed by direct replay, paced at 1 request per second per site (ABDM is about 40 calls). A state that fails keeps its last value, and the run report warns. **Two direct failures in a row switch the table to a browser re-scan**; district figures are then frozen and the run is marked "needs review". Each website link counts as its own source for the two-source rule, so two dashboard links alone can make a survey.

### Open points

- `dashboard_state` was the author's recommendation; the developer said "build" without explicitly choosing it. The portal team may prefer something else.
- Minor items left for later: the financial-year boundary is computed in UTC, the token is refreshed per call, the India total does not use the site's own India figure, and possible collisions in `dashboard_state`.
- Old snapshots are never pruned.
- Drill-down below district (block, facility) is not built.

## 10. File uploads

Code: `app/modules/uploads/`, `app/modules/upload_warehouse/`, and the shared Website code. Spec: `2026-12-14-file-uploads-design.md`; plans in three parts. Portal guide: `docs/frontend-guide.md` §1a.

### What it is

An admin uploads one or more files (up to 20, each up to 50 MB). The backend reads every table in them, shows the same review screen as a Website Search, and the admin saves what they want. Saved tables go through Clean and master and can be merged.

### Why it was built

The old upload took one file into a lone table with no survey, no Clean and no merge, so uploaded figures never reached the Dashboard, KPIs, reports or Nima. Its reader was weak (first Excel sheet only, UTF-8 CSVs only). It also had two safety holes: a file name like `../../x.csv` could write outside its folder, and there was no size cap while reading.

The developer wanted uploads to "work like every other source, just like we get from the websites", **with a fixed set of tables** ("we can't create separate table otherwise there will be n number of tables"). An earlier draft stored uploads as Website tables; the developer rejected it ("do not mix with the websites"). Uploads therefore have their own tables but share the Website code.

### How it works

1. **The portal asks for upload links** (`POST /uploads` with each file's name and size). File names are cleaned, types checked by extension (CSV, TSV, Excel, JSON, PDF, Word, ZIP), limits checked. The backend returns **one signed S3 upload link per file**, valid for 15 minutes, locked to that exact storage key and size range, so S3 itself refuses anything else.
2. **The browser sends each file straight to S3.** Neither Laravel nor this backend carries the file ("no load on server"). Without a bucket (local machines, tests) the link points at a local endpoint instead.
3. **The portal says "start"** (`POST /uploads/{id}/start`). The backend checks each file arrived; a missing one is named and can be skipped.
4. **Reading job** (`upload_read`). Files are read one at a time, through **the same file reader as the Website tab**, and judged with the same signals. Each file is held in memory only while being read; no copy is kept on the server. Broken, password-protected or scanned files are marked unreadable and the rest continue.
5. **Review** (`GET /uploads/{id}`) returns the same shapes as a Website Search, so the portal reuses its review screen. Save-without-forms proposals apply here too.
6. **Save** (`upload_import`) takes the same fields as a Website Save. Each ticked table becomes an `upload_tables` row linked to the file it came from, its values in `upload_raw`, and a record card. A table over 2 million cells is refused, because Save and Clean hold a table in memory.
7. **Clean and master** at `/warehouse/upload/…`, following the Website rules exactly. The code is shared, not copied: the Website warehouse runs with a "table family" setting (Website or upload).
8. **Original files** stay in S3. `GET /uploads/{id}/files/{file_id}` redirects to the original.

### Same file again

A table is replaced when survey + file name + place in the file (sheet, page, table) + year match, **and the states overlap**. The state rule was added on 16 Dec, so the Bihar and UP teams' same-named `district_indicators.xlsx` files no longer replace each other. Another year is added beside the old one.

### Merging uploaded figures

- `POST /datasets/merge` takes `upload_tables` beside `web_tables`, through the same join (district + year with HMIS and Website; district with Census).
- Figures are named `upload_<table>_<indicator>`. Each uploaded table counts as one source.
- Uploaded figures are kept apart everywhere: their own group "Uploaded file" on the Dashboard, the file named in notes and PDFs, their own table in Nima's query view, their own stable keys.
- **One module decides "is this a figure from a table someone gave us, and which kind"**: `merging/figure_kinds.py`. It replaced 14–30 places that used to test whether a name starts with `web_`. **Never test for the `web_` prefix again**; ask that module.
- Uploads go to district tables only; nothing goes to `dashboard_state`.
- Auto refresh does not fetch uploads (there is no address to fetch), but each run's merge includes the survey's uploaded tables so they stay on the Dashboard, and the run report lists them as "Uploaded files (not refreshed)".

### Rules to keep

- **Nothing ever deletes from S3.** This was the developer's decision (14 Dec). A test reads the source code to make sure no delete call exists. Unsaved batches expire after 24 hours, but only their database rows and staging folders are removed.
- No upload row may land in Website tables, or the reverse. Tests check this.
- A Website table and an uploaded table can have the same internal id number. Anything that pairs figures must use "kind + id".

### The old upload endpoint

`POST /ingest/upload` is deprecated but kept, because the portal still used it. It was made safe (file name cleaned, size capped). Removing it is the developer's (now your) call, once the portal has moved over.

### Not built

OCR and pictures, joining several files into one table, state-level uploaded tables, auto-refresh of uploads, streaming for very large tables.

## 11. Merging and the merged tables

Code: `app/modules/merging/`. Spec for the storage: `2026-12-11-dashboard-figures-bundle-design.md`. SQL examples for reading merged data: `docs/reading-merged-tables.md`.

### What merging does

**Merge Data** (`POST /datasets/merge`) joins a survey's sources into one table, one row per district (and year), which everything downstream reads.

- Each source's **master** layer is used, never raw or clean. The merge screen can rebuild master from clean first.
- Census joins on district (`unique_id`).
- HMIS, Website and uploaded tables join on district **and year**. Year-varying sources are joined to each other first, then Census is attached.
- The merged table has one shared `year` column: HMIS's year, or the Website/upload year where there is no HMIS row.
- **A merge needs at least two sources.** Each Website table, live feed and uploaded table counts as one source.
- Merging is a background job. After every successful merge, three follow-up jobs are queued (each in its own error handler, so they never fail the merge): `dashboard_prepare` (AI meaning suggestions, section 13), `dashboard_forecast` (section 15) and `kpi_template_match` (section 12).
- Column names are matched without AI (section 7).

### Where the merged data lives

- **`dashboard_master`**: district rows, for every survey.
- **`dashboard_state`**: state rows from live feeds (the sites' own state figures, section 9).

### The figures bundle (11–14 Dec)

**The problem.** Both tables are shared by every survey. A merge used to add one database column per figure and never removed any. Postgres has a hard limit of 1,600 columns (and keeps counting dropped ones), and the merge refused to go past 1,400. On 11 Dec the local table had 983 columns. Uploads bring 20–60 figures per sheet, so within 10–20 uploads **no survey could merge anything new**. The developer called it "a very serious issue". Two smaller faults came with it: names cut at 63 characters, and renamed Website tables leaving empty old columns behind.

**Options weighed:**

1. One compressed Parquet file per survey in a single database row. Smaller and fast, **rejected** because the developer checks merged data with their own SQL in a database tool and wants to see rows.
2. Numbered columns with a legend per survey. Still capped, unreadable SQL. Rejected.
3. **Chosen:** a fixed set of address columns plus one `figures` column holding "name → value" (JSONB on Postgres).

Also ruled out: a table per survey (the developer rejects "n tables") and one value per row for everything (too slow to rebuild).

**The new shape.**

- `dashboard_master`: `id`, `survey_id`, `_dataset_id`, `_ingested_at`, `unique_id`, `year`, `figures`.
- `dashboard_state`: `id`, `survey_id`, `_dataset_id`, `_ingested_at`, `state_id`, `state_name`, `year`, `figures`.

Every other old column now lives inside `figures`, with exactly the same names as before. Empty values are left out.

**One module owns both tables**: `merging/store.py`. Everything reads and writes through it. It returns one column per figure, in a fixed order (Census, HMIS, Website, then the rest), so callers did not change. A merge never runs `ALTER TABLE` and there is no column limit.

**What changed for users.** A survey now sees **only its own figures**. Before, it saw all 983 columns, mostly empty. A test (`tests/merging/test_same_answers.py`) proves eight screens give the same answers either way. **Not confirmed with the Laravel team:** that their Merged Data page copes with fewer columns.

**The data move happens inside the migration itself** (`d7a3c51e9f20`), because the developer said "I won't remember what needs to be made on server". It checks every id is a number, copies survey by survey, reads each back and compares, and drops the old tables only if every survey matches. It runs in one transaction, so any error leaves the database as it was. It can be undone with a downgrade. Before it is applied, the new code refuses to read the old shape with a clear message, rather than reading wrong data.

### Figure names in the merged table

| Source | Name pattern |
| --- | --- |
| Census | `<column>_census` |
| HMIS | `<column>_hmis`; previous-year columns `<column>_prev_hmis` |
| Website table or live feed | `web_<table name>_<indicator>` |
| Uploaded table | `upload_<table name>_<indicator>` |

Names over 63 characters are cut and given a short hash. Lifting that limit would rename figures and break stored settings, so it was left.

### Merge rules worth knowing

- Two different Website tables with the same name and a shared indicator are refused ("rename one").
- Website and uploaded figures are counted **once per district per year** in every total. Census figures once per district. See the aggregation rule in section 12.
- Rows that exist only because of an uploaded table get the upload's own state and district names.
- A survey whose sources are all state-level (live feeds only) skips the district merge and returns no district dataset.
- `merging/figure_kinds.py` is the one place that says which figures came from a table someone gave us (Website or upload). Use it; never test the name prefix.

## 12. KPIs

Code: `app/modules/kpi/`, `app/constants/kpi_catalog.*`, `dashboard_kpis.py`, `hmis_pct_formulas.py`. Specs: `2026-12-09-kpi-suggestions-design.md`, `2026-12-17-dynamic-kpis-design.md`, `2026-12-17-dynamic-compute-indicators-design.md`. (`2026-11-12-cross-source-kpis-design.md` was **never built**; treat it as an unbuilt idea.)

### The portal's KPIs page, tab by tab

| Tab | What it shows | Where the numbers come from |
| --- | --- | --- |
| Generated KPIs | KPIs the AI proposed ("Auto-generate") or a person asked for in words ("Ask with a prompt") | The AI picks which fixed calculations to run; code runs them |
| Dashboard KPIs | The survey's key figures | The Dashboard's own calculation |
| Template Indicators | Sambodhi's 227 report-template indicators, each with its coverage in this survey | Recipes, or figures matched to the indicator |
| Compute Indicators | A value per district for every covered template indicator | The Dashboard's own calculation |
| Suggested KPIs | Up to 10 ratio KPIs the AI proposes from this survey's data | The Dashboard's own calculation |

### The fixed lists

- **28 Dashboard cards** (KPI-01 to KPI-28, `constants/dashboard_kpis.py`): population, literacy, institutional delivery, ANC 4+, infant mortality, OPD and so on. They use Census and HMIS columns.
- **227 template indicators** (`constants/kpi_catalog.tsv` + `kpi_catalog.py`): Sambodhi's report template, in 8 themes (Demographic, Socio-economic, Communicable diseases, RMNCH, Nutrition, NCDs, Infrastructure, HRH). The TSV holds the text; `FORMULAS` in Python says how to compute about 40 of them. **An indicator with no formula is reported "unavailable", never guessed.**

### The KPIs page follows each survey's data (17 Dec)

**Why:** both main tabs were fixed to Census and HMIS. A survey built from Website tables, uploads or live feeds saw mostly "unavailable". Admins wanted the tabs to follow the survey's own data, as the Dashboard already did.

**What was built (option A: build on the Dashboard's figure list, so numbers never differ from the Dashboard):**

- **`GET /kpi/dashboard`** gained `key_figures`: the Dashboard's cards, then other named figures, then derived rates, then added KPIs, each with name, source, unit, formula in words, value and the view it was valued for. The old `kpis` list is kept so the portal can switch when ready.
- **`GET /kpi/indicators`**: every figure the survey has, from any source, grouped by theme. Nothing is ever "unavailable" here.
- **`GET /kpi/template`**: the 227 indicators in template order, each with its coverage in this survey:

| Coverage | Meaning |
| --- | --- |
| `recipe` | The fixed formula's columns are all present |
| `matched` | A figure in this survey was matched to the indicator |
| `proxy` | A stand-in formula is used (only when nothing better exists) |
| `not_in_survey` | It has a formula, but this survey lacks the columns (the reason says which) |
| `unavailable` | No formula and nothing matched |

Preference when several apply: a person's match, then a recipe, then a match from the source the template names (an NFHS-5 upload for an NFHS-5 indicator), then a proxy, then other matches.

### Template matching (where AI is used)

Job `kpi_template_match` runs after every merge (and on `POST /kpi/template/match`). For indicators with no recipe:

1. **Rules first.** The indicator name (with survey/round/year noise removed) is compared with each figure's name. The kind of number must agree; 187 indicators have no unit, so the kind is read from the name ("percentage", "rate per 1,000", "number of"). A clear single best match is stored.
2. **AI for the rest.** The model gets names, units and sources only, **never values**, and answers by index. Every answer is re-checked in code (the figure exists, the kind agrees, the round does not conflict); failures are dropped.
3. **Round check.** An indicator naming a survey round (NFHS-4, NFHS-5, Census 2011) is never matched to a figure from another round. A plain year in the name does not block; the match then carries a note like "Template asks for 2019-20; this value is for 2023-24".

Matches are shown at once, labelled with how they were found (rule, assistant or person). That was the developer's choice (17 Dec), rather than requiring approval first. Corrections go through `PATCH /kpi/template/matches`: pick another figure, reject ("wrong match", remembered so later runs never repeat it), or hand back to automatic. **A person's choice is never overwritten**, and survives re-merges and table renames.

Known weakness: survey 1 matches only 13 of its 115 NFHS figures. Improving matching is open work.

### Compute Indicators and themes (17 Dec)

- **`GET /kpi/catalog?survey_id=`**: the theme table lists only themes this survey has values for. "Computed" = recipe + matched; "unavailable" = not in survey + unavailable. Without a survey it is unchanged.
- **`POST /kpi/compute`**: one value per district (per state for state-only surveys) for every covered indicator of the chosen themes, from the Dashboard's own calculation at each indicator's period. Themes the survey has nothing for are skipped with a note, not an error, because the portal may still send all 8. A state-only matched figure puts the state's value on each of its districts, marked as such. Flagged values (over 100%) are kept and marked.
- Indicators whose columns exist but hold no value in any period count as "not in survey", so a theme never says "3 computable" and then shows empty columns.
- The old row-by-row calculation is still used for **Auto refresh's KPI history only**, so run-to-run comparisons stay like for like.

### Suggested and added KPIs (9 Dec)

**Why:** free-text KPI requests allow columns that do not exist and formulas that make no sense. The developer wanted a safer way: the system offers suggestions from the survey's own data; the admin picks.

- A suggestion is always **one figure ÷ another × 1, 100, 1,000 or 100,000**. Ratios only, because every single column is already a Dashboard figure.
- Allowed pairs are checked in code: Census can be the denominator for anything; HMIS ÷ HMIS is fine; Website ÷ Website only within the same table or site; HMIS ÷ Website is refused; a rate is never a part.
- Job `kpi_suggest`: the AI proposes up to 15 from a list of figure ids, names and sizes; code checks each (ids exist, pair allowed, not a repeat, value finite, base above zero, a share at most 100%, at least 3 places with a value) and keeps up to 10. The list is never padded.
- **`POST /kpi/added`** accepts only a stored suggestion's id. There is no way to send a formula. Up to 30 per survey.
- **An added KPI becomes a real Dashboard figure**: it appears in the indicator list, Configure, maps, rankings, findings, PDFs and Nima. It is never a default card, so adding one never changes a survey's defaults. If a later merge loses one of its parts, it disappears quietly and the KPIs page says why; it returns when the parts return.

### Generated KPIs and Ask with a prompt

The model is given the column names, a small profile and a few sample rows, and returns **which** calculations to run from a fixed list (sum, mean, count, top N, correlation, describe). Code runs them. Both became background jobs on 9 Dec (`kpi_generate`, `kpi_prompt`), and moved from Claude to gpt-oss, because production had no Claude key and they were already failing. **This was a breaking change for the portal** (start, then poll the job).

### Two rules every KPI surface must follow

**1. The aggregation rule (`kpi/aggregation.py`).** After the merge, Census values repeat on every HMIS period row. So a Census column must be summed over **one row per place**, while an HMIS column is summed over all rows; Website and uploaded figures once per district per year. Ignoring this once produced an all-India population of about **4.4 billion**. **Every surface that adds things up must go through this module.**

**2. HMIS periods are cumulative.** April–June sits inside April–September, and so on. Adding periods together double counts. This is why the old KPIs tab once showed 94.4 million live births against the true 19 million. Use one period, or the full year.

### HMIS percentages

HMIS publishes percentages per district. Averaging district percentages gives the wrong state or India figure (home deliveries: 6.14% averaged against the true 5.37%). For 40 HMIS percentage columns, the count ÷ count formula was found in the data (8 Dec) and stored in `constants/hmis_pct_formulas.py`. When a survey's own rows reproduce HMIS's percentage (at least 95% of districts within 0.06 points), state and India values are computed as total ÷ total. Other percentages stay averages and are described as "average of districts".

## 13. The dynamic Dashboard

Code: `app/modules/dashboard/` (endpoints under `/dashboards`). Spec: `2026-12-02-dynamic-dashboard-design.html` (HTML so it can be printed). Laravel guide: `docs/dashboard-frontend-guide.md`. Earlier quality fixes: `2026-12-02-analysis-quality-pass-design.md`.

### What it is

One dashboard per survey, built from whatever the survey merged, for any sector (health, climate and others). **The backend decides every figure, panel, chart type, finding and number; Laravel only draws.** The page shows, in order: a filter bar (period, place, level, theme), "What stands out" (the top 5 findings, each a sentence and a small chart), up to 8 cards, "Where to act", "Explore" (every chart that passes its rule), "Looking ahead" (estimates, section 15), and data notes.

### Why it was built (decision of 2 Dec)

The old "Public Sector Dashboard" was built by Laravel with its own calculations and always the same ten panels for one indicator. Real problems:

- **Empty or meaningless panels** for new data (survey 102, Meghalaya live feeds: empty trends, an India map almost all grey).
- **Impossible values ranked as best** (Karaikal ANC 4+ coverage 153%; 66 state values above 100% in survey 101).
- **No warnings** (infant mortality 11.8 is only what facilities reported; the official SRS figure is about 30).
- **Panels shown when they said nothing** (a correlation of −0.16).
- **Two systems computing the same numbers differently** (Live Births 18.99 million in Laravel, 94.4 million on our side).

So the developer decided the dashboard belongs to the backend. Three product shapes were weighed: smart panels only (still a wall of charts), **findings first with smart panels below (chosen**, modelled on Power BI Quick Insights and Tableau Explain Data), or ask-first through Nima (empty page, a model call per view, hard to trust).

### How a view is built

1. After a merge, job `dashboard_prepare` stores the meaning of every figure (see AI below).
2. The portal calls `GET /dashboards/{id}/filters`, then `POST /dashboards/{id}/view`.
3. The backend loads a cached context for the survey (the 4 most recent surveys are kept in memory, keyed by the newest merge record by date), works out values per place and period through the shared aggregation, adds trust flags, runs the finding detectors, ranks them, applies the panel rules and builds each chart.
4. A click, filter change or drill-down sends a new `/view`. At India level the map shows states; inside a state, its districts.
5. **The same filters always give the same answer.** No model runs at view time.

Other endpoints: `POST /{id}/panel` (one panel, or another chart type), `GET /{id}/figures`, `GET|PATCH /{id}/config` (Configure), `POST /{id}/prepare`, `GET /{id}/export.csv`, `GET /maps/*.geojson` (map outlines).

### Panel rules (fixed, in `rules.py`)

Each chart is shown only when the data supports it. Examples: a trend needs 3+ periods; a map needs a rate (or a count turned into per 1,000) and values for at least half the areas; a ranking needs 5+ places; a funnel needs 3–6 counts that never grow. "Never" rules: no line from one period, never add rates, no map shaded by raw counts, no India map for one state's data, no flagged value in rankings, no green/red for a neutral figure, no pie charts, no dual axes, at most 8 colours. All thresholds are starting values, tuned on surveys 101 and 102.

### Findings (fixed, in `findings.py`)

Types: stands out, gap to parent (state vs India), change, turning point, concentration, moves together, behind on many, people affected, data warning. Each finding has a score (size × reach × reliability); the top 5 are shown, at most 2 per figure and 2 per type. **Sentences come from fixed templates, and every number in a sentence is listed with where it came from.** Findings carry a key that Configure can use to dismiss them.

### Trust flags

- **Over 100%** for a percentage, or a **negative count**: kept in totals and card values (so cards match sources and PDFs; the card is flagged), but **left out of rankings, movers, gaps, findings and best/worst**. Do not "fix" this.
- **Reported only**: a note that the official number differs.
- **Low coverage** (under half the places): the map is hidden.
- **Counts never get a map.**

### Configure

One setting per survey, applying to everyone: figure names, direction (higher is better or worse), theme, hidden figures, headline, up to 8 cards, panel hide/pin/chart type, dismissed findings. Each save carries the version it was based on; a stale save gets 409 and the portal reloads. Settings are stored under **stable keys** that survive renames (`web:<table id>:<field>`, `rate:<formula>:<id>`, `upload:<table id>:<field>`), because a renamed Website table keeps its old name in the merged table until the next merge.

### Charts and maps

On 3 Dec the developer switched from ECharts to **ApexCharts** (charts) and **Leaflet** (India maps). Each panel says its renderer: `apexcharts` (ready-to-draw chart settings as plain JSON, every data point carrying its tooltip, label and click filter), `leaflet` (area colours, tooltips, legend; outlines from our map endpoint), or `table`. **No background map tiles**, because street tiles draw India's borders differently. ApexCharts draws the first bar at the top, so bars are sent best first. Laravel builds no custom charts and must not compute, round, re-sort or recolour anything.

### Where AI is used

Only in the background job `dashboard_prepare`, after each merge. For figure names the indicator dictionary does not know, the model suggests: direction, theme, a short readable name, funnel step order, and count/rate/running total. **It sees ids, names, units and table names, never values.** One batched call (up to 60 figures), answers outside the allowed values dropped, cached by fingerprint so a re-merge with the same figures makes no new call. **Which value wins: a person's Configure > the dictionary > the AI > the default.** With no key or a failed call, unknown figures stay "neutral" and the dashboard still works. A test fails if any model call happens during `/view`.

### The indicator dictionary (2 Dec)

Before the Meghalaya demo on 3 Dec, a check of survey 102 found percentages stored as counts, almost every direction "neutral", ugly names ("Pregnancy id", "… (2)"), districts ranked by raw counts, and running totals labelled as the save date's financial year. The fix (approach A, approved 2 Dec) was one generic **indicator dictionary** (`constants/indicator_dictionary.py`), seeded from HMIS labels, the 227 template indicators and the 28 cards, plus hand-written maternal and child health concepts. Matching is all-words-in-any-order, most specific wins. It gives names, kinds, directions, themes, the base a rate is a share of (never guessed), and funnel steps. It also adds **derived rates** where both parts exist in the same table or site (for example maternal deaths per 1,000 deliveries; note this is **not** MMR, which needs live births × 100,000). The same day, Meghalaya's 5 post-2011 districts were added to the district list.

### Tables

`dash_figure_meta`, `dash_config`, `dash_prepare_runs`, `dash_column_keys` (migration `c91d2e7a5f30`). They use the prefix `dash_` because Alembic deliberately hides tables starting `dashboard_`. If the migration is missing, the dashboard falls back to dictionary meaning and defaults, with a warning.

### Open points

- Official reference values for "reported only" figures (for example SRS infant mortality by state): which list, and who maintains it.
- Theme vocabulary: free text today.
- Who may use Configure now that logins exist (today: anyone with edit access).
- `/dashboard-report/options` and `/summary` (the older state-report summary) still feed the test portal's Dashboard page. The real portal should use `/dashboards`.

## 14. PDF reports, designs and Hindi

Code: `app/modules/dashboard_report/`. Specs: `2026-12-01-state-reports-design.md`, `2026-12-03-filtered-themed-reports-design.md`, `2026-12-03-report-insights-design.md`, `2026-12-04-report-languages-design.md`, `2026-12-09-report-design-previews-design.md`.

### What it is

An admin picks filters (period, level, theme, indicator), places (states, districts, All India, or all states), a design and a language, and presses Generate. A background job makes **one PDF per place** and stores it on S3. People download and share the PDFs (for example on WhatsApp).

### How it evolved

1. **1 Dec, state reports.** One PDF per state for a demo, with cards, insight sentences and charts, drawn with reportlab. The backend computed everything; the decision was "no model writes a number or a sentence".
2. **3 Dec, filtered and themed reports.** The old report computed separately from the new Dashboard, so the PDF could disagree with the screen, ignore Configure, and rank values over 100%. Rebuilt so that **each PDF is the Dashboard's own view for that place**, rendered as HTML and printed by a headless Chrome. Sambodhi had four HTML report designs; the PDFs follow their style. The theme filter was also made to narrow the Dashboard's cards (developer's pick).
3. **3 Dec, insight-first.** The developer said "a report means insights already, rather than finding them out". The Dashboard gained an optional `insights` section (only the report asks for it): overall insights, where to focus, and 2–3 sentences per indicator.
4. **4–8 Dec, Hindi.**
5. **9 Dec, design pictures** for the picker.
6. **15 Dec,** projections switched to the stored Chronos estimates (section 15).

### Pages of a report

Coloured cover → At a Glance (cards + "The story in brief") → Overall insights + Where to focus → Indicator by indicator (blocks with 2–3 insights and a small trend line when there are 3+ points) → Looking ahead (only when estimates exist) → Evidence in Brief (the main indicator's map, ranking and table) → Notes & Sources → white back cover. The Sambodhi logo is on the covers (a white-letter copy on dark covers). Empty parts are left out.

### How printing works, and why it is built so carefully

- The HTML is built with Jinja2 (with escaping on, because place names come from data). Fonts (Work Sans, Noto Sans Devanagari) and chart libraries (ApexCharts, Leaflet) are shipped with the code; nothing loads from the internet.
- A dedicated Chrome opens the page at a fake address (`https://report.invalid/`); every other request is aborted. Chrome is also launched behind a dead proxy with names that cannot resolve, because request interception does not see WebSockets. **The print browser has no internet at all.**
- The page window is 672 pixels wide (the printable width), or Chrome shrinks every page.
- The page's script draws the charts and maps and then signals it is ready; after 60 seconds without that signal, the place fails with "Charts did not finish drawing".
- A watchdog kills a hung Chrome; the next place relaunches it. One report browser at a time.
- **Report jobs have their own single worker**, never the shared pool, so a long report never blocks fetches.
- One place failing does not stop the others.

### Designs

`radial_tiles`, `triangles`, `mosaic`, `blocks`. Each design sets only colours and artwork; the layout is shared. The default is the survey's last report's design, otherwise `blocks`. The artwork was extracted from Sambodhi's HTML templates by `scripts/build_report_designs.py`.

**Design pictures for the picker** (9 Dec, developer chose signed S3 links): `scripts/build_design_previews.py` prints a sample Bihar report per design and saves the cover and first page as pictures (committed). **Re-run it after any design or layout change**, or the pictures go stale. The pictures are uploaded to S3 once (named by their content) and given signed links valid for an hour. Without a bucket, a backend address serves them. A missing picture or S3 failure shows colour swatches instead.

### Storage and downloads

- With `AWS_BUCKET` set: PDFs go to S3 at `nimbli-reports/state/<job id>/<place>.pdf`. Otherwise to `PLATFORM_REPORTS_DIR`.
- Our download address redirects to a fresh signed S3 link valid for 5 minutes. The portal's proxy must pass the redirect to the browser, not follow it. **Never share a signed link**; it expires.
- The report history (`GET /dashboard-report/reports?survey_id=`) is built from the jobs table; no separate reports table.
- Sharing, deleting reports and S3 clean-up rules are not built. Sharing is Laravel's job.

### Hindi reports

**Why:** state officials read reports in Hindi.

- The request takes `language` (`en` or `hi`). Hindi is offered (in `/dashboards/{id}/filters`) only when a translation key is set.
- The job builds the English view, then swaps every printed text:
    - Headings, labels, units (crore, lakh, points), states and month names: fixed Hindi in code (`i18n.py`).
    - **Numbers are never sent to the translation service.**
    - Sentences, notes, indicator names and district names: translated by a service.
- **Services.** The developer first chose Sarvam AI (4 Dec). On 8 Dec they supplied a **Google Cloud Translation** key and asked to use Google; Sarvam stays as the fallback. Google is used when `GOOGLE_TRANSLATE_API_KEY` is set.
- **The number check.** A translation is used only if its numbers (and units) equal the English. Otherwise the English text stays and is counted; the Notes page says how many stayed English. Google wrote small numbers as words ("2 of 4"), failing about 20% of texts, so numbers are now wrapped in "do not translate" markers; failures fell to 1 of 88. "3rd of 36" is sent as "rank 3 of 36".
- **Memory.** Checked translations are stored in `report_translations` and reused, so each text is paid for once. A person can correct one (`PATCH /dashboard-report/translations/{id}`); a person's correction is never overwritten and must keep the numbers.
- A fatal service error (key, credit, rate limit, unreachable) fails the remaining places at once.
- Hindi is refused without a key or without the migration (`42103d6f5bfb`).

Open: a native speaker has not checked the fixed Hindi wording. The on-screen Dashboard stays English. Only Hindi is offered (other languages need a font and a native check each).

### Fallback without Chrome

If Chromium is missing or browser mode is off, states and All India get the old simple reportlab layout (English only, with a notice on page 1), and districts fail with the install hint. **Remove this fallback once Chromium is confirmed on the server.**

### Where AI is used

None in the report content. Every sentence is a fixed template filled by code. "AI writes the summary from computed facts" was considered and rejected (varies between runs, costs per report, fails when the key expires). The only outside services are the translators (Hindi only, number-checked) and the Chronos estimates (numbers only, section 15).

## 15. Predictive estimates ("Looking ahead")

Code: `app/modules/forecast/`. Spec: `2026-12-14-predictive-estimates-design.md`. Plan: `2026-12-15-predictive-estimates.md`.

### What it is

After every merge, the next two years of every Dashboard figure are estimated at every place (India, states, districts) and stored. The Dashboard shows a "Looking ahead" section (up to 6 charts: actual line, dashed estimate, a range band, one sentence) and the PDF has a "Looking ahead" page.

### Why

Admins wanted to see where key figures are likely to be, from the survey's own history, for any survey. The developer asked that these be shown as "predictive numbers, not necessarily what will occur next year". It replaced the old straight-line projections in the PDFs, which were the least accurate method tested.

### How the model was chosen (backtest of 14 Dec)

Real HMIS full-year reports from 2008-09 to 2019-20 (Meghalaya, its 11 districts, every state's India row, 102 indicators). Each method guessed a hidden year:

| Method | Yearly: typical miss | From quarters: typical miss |
| --- | --- | --- |
| Same as last year | 7.8% | 11.1–13.4% |
| Old straight line (PDF) | 12.2% (worst) | – |
| AutoETS | 10.0% | 11.2% |
| Chronos-2 | 8.8% | 12.8% |
| Chronos-3 small | 7.9% | 10.1% |
| **Chronos-3 mini (chosen)** | **8.2%** | **9.5% (best)** |

On yearly data nothing beats "same as last year" by much; quarterly data helps clearly. The ranges were honest: 87% of real values fell in the yearly band, 84% in the quarterly band. **The developer chose `amazon/chronos-3-mini` on the server's own CPU** (not Bedrock: Chronos is not offered there, and the larger versions need a GPU). Paid TimeGPT was rejected because data would leave our servers.

### How it works

- Job `dashboard_forecast`, queued after every merge, on its own single worker. Never fails a merge. Can be re-run with `POST /dashboards/{id}/forecast`.
- The series are built from **exactly the values the Dashboard shows**, so the last actual point equals the card.
- Yearly by default. **Quarterly for HMIS counts** when every year has all four cumulative periods (each quarter = that period minus the one before); the next year is the sum of its quarters. Percentages are always yearly.
- **No estimate when:** fewer than 5 yearly points or 8 quarters; a recording break leaves too few points after it (the same break rule Nima uses); the range is wider than the value ("too irregular", stored but never shown); or **the data is too old** (the first year to estimate has already passed). Data ending 2019-20 is never used to "estimate" 2020-21 or 2027; the Dashboard says "No estimates: the latest data is for …".
- **The model runs in a separate Python environment** (`venv-forecast`) as a separate process. **The web server never imports PyTorch or Chronos.** Two reasons: memory is given back after each run, and Chronos needs a package version that clashes with the assistant search packages.
- Results are clamped (% between 0 and 100, counts at 0 or above). Quarterly ranges are the sum of the quarters' bounds (conservative).
- Run outcomes: succeeded, partial (time budget hit; rows that came back are kept), unavailable (environment missing; the previous run stays), failed.
- **A stored run older than the latest merge shows "Estimates are being updated"**, never old numbers.
- Sentences are fixed templates and always say the next value and whether it is up or down. Footnote: "Estimates from past values by a forecasting model (Chronos). Not a certainty: real values depend on what changes."

### Setup (once per server)

1. Create `venv-forecast` with Python 3.12 and install `requirements-forecast.txt`.
2. Run `scripts/forecast_setup.py` with that environment. It downloads the model into `data/models/`; afterwards the worker runs offline.
3. Set `PLATFORM_FORECAST_PYTHON` to the full path of that environment's Python.
4. Apply migration `f3a91c7e2d54` and re-merge (or call the forecast endpoint).

Cost: about 0.75 GB extra memory while it runs, about 1.5 GB disk for the environment and 200 MB for the model. A nationwide HMIS survey can have about 130,000 series, which is why the run has a time budget (`PLATFORM_FORECAST_TIMEOUT_SECONDS`, 1800) and stores results as they arrive.

### Checking accuracy

`scripts/forecast_backtest.py --survey <id>` hides each series' last year and prints the typical miss against "same as last year", and how often the real value fell inside the range. Re-run it before changing the model or the settings.

### Where AI is used

Chronos is a time-series model, not a language model. It produces only numbers (middle value, low, high). It writes no text, never runs while someone views a page, and is never in the web process. Turn off with `PLATFORM_FORECAST_ENABLED=false` or an empty `PLATFORM_FORECAST_PYTHON`.

### Not built

Nima answering "what will X be next year", what-if sliders, targets and alerts, larger models. HMIS's F.1 tree ends at 2019-20, so with the "too old" rule, a survey whose data ends there gets no estimates. Estimates show up only for surveys with recent data.

## 16. Auto refresh (workflows)

Code: `app/modules/workflows/` (engine) and `app/modules/workflows/etl/` (the ETL refresh type). Spec: `2026-11-23-etl-agent-design.md` (part 1). Plan: `2026-11-23-workflow-engine-etl-refresh.md`.

### What it is

A saved pipeline per survey that runs on a schedule (daily, weekly or manual, at a time of day in India time): fetch each source → clean and master → merge → KPIs → checks → report. It runs by itself at night, and the portal shows the runs.

### Why

The client wanted research.nimbli.ai to "run itself": a dashboard built from HMIS, NFHS and Census should refresh daily or weekly and produce a report (23 Nov). Before this, a person clicked every step by hand, nothing remembered a survey's sources, there was no scheduler and no history.

Three shapes were weighed:

- **A.** One AI agent that decides the steps each run. Rejected: the steps are the same every time; letting a model choose adds risk, is hard to test and can damage data.
- **B. Chosen.** A fixed, coded runner plus a scheduler, with AI only at the edges (the report's summary paragraph, the chat).
- **C.** An external workflow tool (Airflow, Prefect, Temporal). Rejected for now: new infrastructure for each white-label client, and it duplicates the job system. Revisit if runs outgrow one server.

### How it works

- **Engine and types.** The engine (stores workflows, runs and step records, schedules, keeps KPI history, compares runs, builds PDFs) knows nothing about ETL. A "type" registers its settings and steps. `etl_refresh` is the first type. Monitoring was meant to be the second. **Keep the engine free of ETL names**; that is what lets new types plug in.
- **Adopt.** A draft pipeline is built from the survey's past fetch jobs and saved Website tables, so existing surveys can be scheduled without re-entering anything.
- **Refresh policy per source:**
    - `once`: never changes (Census 2011, NFHS-5). Fetched once.
    - `recent_years: N`: HMIS, default 2. Re-pulls the current and previous year, because the current year fills in month by month. **A year's old rows are deleted only after its new pull succeeded.**
    - `every_run`: files and APIs that update in place; live feeds.
- **Sources keep up with the survey.** Each run first adds anything the survey fetched or saved since that the pipeline doesn't cover. The report says "Added to the refresh: …". A removed source is remembered so runs don't add it back.
- **Runs** have their own single worker, never the jobs pool. They call the services directly (queuing jobs and waiting would deadlock the pool). Each step writes a record (status, times, rows, warnings, error).
- **Failure rules (refresh safety):**
    - A source that failed this run is not rebuilt; its last good master stays. The run is "partial".
    - **The merge runs only when every rebuild succeeded.** A failed merge leaves the merged table untouched.
    - One run per survey at a time. A manual run while one is going gets 409; a scheduled one is recorded as skipped.
    - A server restart marks a running run "interrupted"; the next slot runs it again.
- **Checks** are done by code, comparing with the last good run: rows per source dropped over 20%, a KPI column gone, fewer districts matched, a KPI moved over 25% at India or state level, new periods arrived. Warnings never stop a run.
- **Scheduler.** A background thread ticks every 60 seconds. It claims a due workflow with a conditional update (so two servers cannot both take it) and computes the next slot from now, so downtime gives one catch-up run, not one per missed slot. Default slots are spread over 01:00–05:00 India time. `PLATFORM_WORKFLOW_SCHEDULER_ENABLED=false` turns it off (tests do).
- **KPI history** (`metric_snapshots`) is stored per period (never summed across periods). India and state rows are kept for every period; district rows only for recent periods; Website values per district and year. "What changed since last week" is a code comparison of this run against the last.
- **The report** is one PDF per run (reportlab), in `PLATFORM_REPORTS_DIR`. It has one AI-written summary paragraph, which passes the number guard; if it fails, a code-built summary is used. Turn off with `PLATFORM_LLM_REPORT_SUMMARY=false`.
- **Live feeds** are refreshed by direct replay, with the browser fallback (section 9). **Uploads** are not refreshed but are always included in the merge (section 10).
- **Notifications** were removed on 2 Dec (developer's decision): the portal reads the runs instead.

### Partners (white-label)

Every workflow and agent table has a required `partner_id`. Nimbli is the default partner (`PLATFORM_DEFAULT_PARTNER_ID`, default 1; **the real id was never confirmed**). On 29 Nov the developer decided to hide partners for now: no endpoint takes or returns `partner_id`. Older tables (scans, Website tables, datasets, Census/HMIS layers, jobs) have no partner column at all. Before a second partner goes live, partner checks and columns are needed on those. The planning conversation is saved in `context_server_architecture_whitelabel_also.md` (one deployment, partner found from the web address, logo and colours per partner).

### Open points

- The portal team never confirmed that its dashboard picks up a scheduled refresh (assumed: it reads the merged table per survey).
- Monitoring as a second workflow type was planned, not built.

## 17. Nima, the assistant

Code: `app/modules/agent/` and `app/llm/`. Specs: `2026-11-23-etl-agent-design.md`, `2026-11-30-agent-langgraph-design.md`, `2026-12-08-nima-query-design.md`. Plans: `2026-11-23-agent-core-etl-capability.md`, `2026-11-30-agent-langgraph.md`, `2026-12-08-nima-query.md`.

### What it is

A chat panel per survey. People ask about the survey's data ("which districts have the lowest institutional delivery?", "what changed since last week?") and can ask for changes to the refresh ("add this source", "run it now"). Nima answers from stored data and **proposes** changes, which a person approves. The name "Nima" was given on 1 Dec.

### The model and why

- **gpt-oss-120b on AWS Bedrock (Mumbai region)**, through Bedrock's OpenAI-compatible address. Chosen with the client and CEO (19–21 Nov), argued at length: data stays in India, no training needed, cheap (estimated about ₹2,000 a month at 70 million tokens in and 15 million out).
- **RAG plus tools, no fine-tuning.** Search uses pgvector with a local Hugging Face embedding model (`intfloat/multilingual-e5-small`, handles Hindi and English), not Bedrock embeddings. Without pgvector it falls back to keyword search.
- **Shape "B":** a chat front door plus fixed workflows. Code runs the steps; the model only does judgement parts. Nothing changes without approval. **The model never produces a number.**
- **Never send `response_format`** to this endpoint: it returned broken JSON in 5 of 7 tries. JSON is asked for in the prompt and checked with Pydantic.
- **Key:** a long-term Bedrock API key (starts `ABSK`). Short-term keys die within 12 hours, and Nima then answers 503 for everyone (this happened on 26 Nov). A "Claude on AWS" key was rejected.
- Every model call is logged in `llm_calls` (purpose, tokens, time; never the prompt).

### How a chat turn works

The turn is a **LangGraph** graph (30 Nov, developer's choice, as the base for future flows), using the official OpenAI SDK.

1. **Start:** load the conversation, remove personal details (phones, emails, Aadhaar-like numbers), pick the capability, build the instructions.
2. **Tool loop:** the model calls tools (at most 10 per question), reads results, and writes the answer.
3. **Checks:** the number guard, the place check and the answer check (below).
4. **Finish:** save, then fold older turns into a running summary in the background after the reply is sent.

The scope (partner, person, survey) **always comes from the request**, never from the model. The model cannot reach another survey.

**What the model sees of a chat:** the last 6 questions (the latest with its look-ups, older ones as question + answer) plus a summary of everything older.

### Two ways of reading data

`PLATFORM_AGENT_DATA_TOOLS` chooses:

- **`lookups` (the default in code, used when the setting is unset).** Fixed tools: list columns, find an indicator, aggregate one figure. Code ranks places itself (the model once sorted a list cut at 50 rows and got the top 10 wrong). The Dashboard's ready-made formulas are used before any model-built one (the model once invented "literacy = literate ÷ illiterate").
- **`query` (built 8 Dec).** **Why:** testing on survey 101 found a new failure with almost every new kind of question. The developer's point: you cannot list every scenario, so a fixed menu of look-ups will always miss the next question. Now the model writes **one read-only SQL query**, and code checks and runs it over a safe, in-memory copy of **that one survey's** data (DuckDB, no file or network access, 512 MB, 10 seconds, 200 rows kept, 50 shown to the model). The copy has six tables: `places` (Census, once per district), `hmis` (district × period), `web` (district × year), `uploads`, `state_figures` (live feeds' own state values) and `figures` (the catalogue, including how each figure combines across places).

**The checks in query mode refuse the known traps** before running: averaging a rate that has a total ÷ total rule; adding HMIS across cumulative periods; ranking flagged values; adding live-feed districts into a state value; joining state values to district rows in one total (that once gave 2.3 billion cards); averaging per-place ratios. Only allow-listed functions run. Each refusal tells the model how to fix its query.

**Production runs Nima in `query` mode, and it works well there** (confirmed by the developer at handover). The server's `.env` sets `PLATFORM_AGENT_DATA_TOOLS=query`. The default in the code is still `lookups`, so a new server or a local machine without that setting gets `lookups`. Set `query` explicitly anywhere Nima should behave as it does in production. Changing the code default to `query` is a small, safe follow-up.

### Keeping answers right

- **Number guard** (`app/llm/guard.py`): every number in a reply must appear in the tool results of this turn or recent turns (allowing rounding and lakh/crore forms). Then the **place check** (`app/llm/places.py`): a number written beside a place must belong to that place. A failure gets one rewrite, then the answer is replaced by the tool result as a table.
- **Answer check** (`agent/review.py`, on by default, `PLATFORM_AGENT_REVIEW_ANSWERS`): one short extra model call (about 460 tokens) asks whether every part was answered, the cautions said, the right figures used and no internal names leaked. A failed answer gets one more try; a second attempt never ends worse than the first.
- **Numbers the model worked out itself** (in its head, not by query) are sent back once to be queried.
- **Cautions** are attached to figures with recording breaks (2019-20 Measles to MR: counts fell tenfold), figures most districts leave empty, "%" figures that are really counts, and small bases.
- **Voice rules** (9 Dec, developer): a knowledgeable colleague, two to four sentences for a simple question, no technical words (no table, column, query names), never explain how numbers were worked out unless asked.
- **Data the survey lacks** (14 Dec, developer): Nima says kindly, in one sentence, that it is not included in this survey, and stops. No closest figure, no suggestions. This replaced an earlier "give the closest figure" rule after a Website-only survey answered a Census question with a count of districts.

### Proposals and approvals

"Propose" tools (add a source, remove a source, change the schedule, run now) only create a **pending action**. The change happens when a person approves it (`POST /agent/actions/{id}/approve`). A proposal based on an older version of the workflow is refused. Adding a source first runs a **sample fetch** that writes nothing to the survey's real data.

### Capabilities

The agent core knows nothing about ETL. ETL is one "capability" (tools, action handlers, an instructions block). Survey creation and monitoring were meant to be added as further capabilities; routing between capabilities switches on automatically once there are two. **No LangGraph checkpointer yet**: add one when a flow must pause across messages (survey creation).

### Limits and history

- **Daily limits** (reset at midnight India time): 100 questions per person (`PLATFORM_LLM_USER_DAILY_MESSAGES`) and 5 million tokens for the whole server (`PLATFORM_LLM_DAILY_TOKENS`). Past them, chat answers 429.
- **Time:** about 45 seconds per reply.
- **Chat history:** `GET /agent/conversations` lists a person's chats; sending an old `conversation_id` continues it. An unknown id, or another person's, starts a fresh chat.
- **The person** is taken from the signed note (section 19). The old `user_id` parameter is read only during the switch-over. Old chats move to the signed person once, only when Laravel signs the old name (`legacy_user`).
- **Languages.** Tested 2 Dec: the model understood and answered in 14 of India's 22 scheduled languages, but picked wrong figures in several; "answer in English, then translate" fixed 7 of 8. Khasi failed (answered in Mizo). Not built into Nima; it answers in the language it is asked in, without guarantees.

### Testing Nima

- Tests never call the real model (a fake is injected; the key is blanked).
- `scripts/generate_agent_tests.py` writes questions for any survey, with expected answers from an independent calculation. `scripts/run_agent_eval.py --survey <id>` runs them against the real model and database. **It costs money and needs a working key and the migrations applied.** `scripts/list_agent_questions.py` lists real questions people asked.
- On 8 Dec the developer judged Nima "not production ready: any question it hasn't seen can't be answered properly", which led to query mode. Their direction: fix classes of problems, not single questions, and measure pass rates across several surveys.

### Open points

- The code default is still `lookups` while production uses `query`; consider changing the default to match.
- A thumbs up/down on answers was agreed for the to-do list (8 Dec): new table, a rating endpoint, the reply returning its message id, Laravel drawing the buttons. Not built.
- Removing the `user_id` parameter once the portal sends notes.

## 18. Gemini AI data and the data quality score

### Gemini AI data

Code: `app/modules/ai_data/`. Endpoints under `/ai-data`.

**What it is.** An admin types a request ("district-wise sex ratio for Bihar") and `POST /ai-data/fetch` asks Google Gemini, with Google Search turned on, for a table. It can also ask for all of one source's columns (Census or HMIS names) in batches.

**Why it is kept separate.** A table from Gemini is model output: values may be misremembered or estimated. So:

- It is stored **only** in its own tables (`gemini_fetches`, `gemini_raw`, `gemini_clean`, `gemini_master`), created with plain SQL in `ai_data/store.py`.
- **It never goes into the Census/HMIS warehouse, the datasets table or the merged table.** It never reaches the Dashboard, KPIs, reports or Nima.
- Each fetch records the prompt, the model, the sources Gemini named per column, the web pages its search used, and which columns it called estimates. Every result carries the warning "AI-generated by Google Gemini. Not an official dataset…".

Settings: `GEMINI_API_KEY`, `GEMINI_MODEL` (default `gemini-3.8-flash`), `GEMINI_RPM` (10 calls per minute), `GEMINI_RETRIES`. This feature predates most of the others and was not changed in this period, apart from the edit-access rule (it costs money).

### Data quality score

Code: `app/modules/cleaning/quality.py`. Spec: `2026-12-04-clean-quality-score-design.md`.

**What it is.** Every Clean (Census, HMIS, Website, upload) shows a score before and after, for example "Data quality 62 → 91 (+29)", with a line per check.

**Why.** When an admin pressed Clean, nothing told them whether the data got better.

**The four checks** (each a percentage; the score is the plain average of the checks that apply on both sides):

1. **Filled-in cells.** Blanks and placeholders ("NA", "-") count as empty on both sides, so turning "NA" into a blank does not fake a gain. **Skipped for HMIS**, whose raw layout spreads one place over several partly filled rows.
2. **Numbers readable.** In number columns, the share stored as real numbers rather than text like "1,234". Website raw values are always text, so Website tables start at 0% here.
3. **Unique rows.** No exact copies within the same fetch.
4. **Places recognised.** The share of places found in the district master, within their state.

Scores are saved in `clean_scores` (migration `5c2e8f1a9d47`) when the Clean is for one survey, and read by `GET /warehouse/{connector}/quality`. Auto refresh's nightly cleans are scored too. On real data (8 Dec): Census 100 → 100, HMIS 96 → 96 with 89 places unrecognised (post-2011 districts and spellings like Gurugram), meghealth Tableau tables 67–75 → 99–100. No AI is involved; it is pure counting.

Not covered: generic `ds_` datasets and the merged data.

## 19. Authentication and access

Code: `app/core/service_auth.py`, `access.py`, `access_rules.py`, `owners.py`. Spec: `2026-12-16-service-authentication-design.md`. For the Laravel team: `docs/service-auth-contract.md` and `docs/frontend-guide.md` §11. Server steps: `docs/deploy-guide-service-auth.md`.

### Why it was built

Checks on 10 and 16 Dec found that **the backend was open to the whole internet**. `research.nimbli.ai/etl/health`, `/etl/docs` and `/etl/openapi.json` answered anyone, and none of the 117 endpoints checked the caller. Anyone could read any survey, read anyone's Nima chats, make the server visit any address, run up paid translation, or delete things. The portal's login never reached the backend: Laravel uses a session cookie the backend cannot read, and calls the backend from its own server with nothing saying who is asking.

The developer said (10 Dec) that security and keeping each person to their own surveys is "the most important thing".

### The design: three locks

1. **The door.** The backend listens only on the server itself (`127.0.0.1`), not the internet.
2. **The note.** For every call, Laravel makes a short-lived **signed note** (a JWT) saying who is asking, which survey, and whether they may view or edit. It is signed with a private key **only Laravel holds** (EdDSA / Ed25519). The backend holds only the public half, so it can check notes but never make them.
3. **The survey check.** Laravel decides survey access before making a note ("no access, no note"). The backend refuses anything outside the note's survey.

**Options rejected:** a fixed shared key plus a user header (one leak lets anyone act as anyone forever); a shared secret (every service could forge notes); the browser calling the backend directly (possible later); the backend reading the portal's access rules from MySQL itself (the rules would be written twice and drift; this is the fallback if Laravel cannot do its part); reading the Laravel session (impossible); network lock only (needed but not enough).

### The note

Claims: issuer `nimbli-portal`, audience `etl`, `sub` = the person's MySQL `users.id` (or `system:<task>` for background work), `role` (user, admin, system), `survey`, `access` (view or edit), lifetime at most 120 seconds (use 60), and a unique id traced in both sides' logs. Optional `legacy_user` carries the old Nima user name, signed, for moving old chats. No names or emails.

### Every endpoint has a rule

`app/core/access_rules.py` has one rule per endpoint. **A test fails if any endpoint lacks a rule**, and at run time an endpoint without a rule is admin-only. **When you add an endpoint, add its rule** and a row in `docs/frontend-guide.md` §11 (a test checks that list too).

| Rule | Passes when |
| --- | --- |
| open | always (health, map outlines, design pictures) |
| signed_in | any valid note |
| view / edit | every `survey_id` in the address, query or body equals the note's survey, with enough access |
| object view / edit | the job, dataset, scan, upload, table, workflow, run or report belongs to the note's survey |
| own | Nima chats and proposals belong to the note's person |
| admin | the note's role is admin |
| list | non-admins see only their own survey |

Endpoints that cost money (translation, Gemini, KPI generation) need edit access. Objects named in a request body (merge inputs, Save items) must all belong to the note's survey. To support this, `jobs`, `scrape_scans` and `upload_batches` gained a `survey_id` (migration `b7e2d4a9c163`, which also fills it for old rows).

### Modes

`PLATFORM_AUTH_MODE`:

- `off`: no checks. **For local development only; a local `.env` needs it.** Tests use it.
- `report`: decide and log, never refuse. Used during the switch-over.
- `enforce`: refuse. **This is the default when unset.** With no public key configured, every call except open ones gets 503.

Refusals come back as `{"detail", "code"}`: 401 (`auth_required`, `auth_invalid`, `auth_expired`), 403 (`survey_mismatch`, `survey_required`, `edit_required`, `admin_only`, `not_yours`), 503 (`auth_not_configured`, `access_unavailable`). One audit line per call goes to the `app.access` log (never the note itself). CORS was removed. `PLATFORM_API_DOCS=false` hides the docs pages.

### Rollout plan

0. Hide the docs pages; test the portal's survey rule with **two different accounts** (probing other people's surveys on the live site was not allowed during this work).
1. Apply migration `b7e2d4a9c163`, then deploy in `report` mode. **The server will not start on this code without that migration.**
2. Laravel ships its note maker.
3. Watch the log for a full working week (the deploy guide explains how to read it).
4. Close the door: uvicorn on `127.0.0.1`, remove Apache's public `/etl` proxy, Laravel calls the local address, databases local only.
5. Switch to `enforce`.
6. Remove Nima's old `user_id` parameter.

Going back at any point is one setting: `report`.

**Signing keys** are made on the server by `scripts/make_service_keys.py --kid <name>`. The public line goes in the backend's `.env`; the private key goes to the Laravel team **only by a safe channel**. Never use the test key pair printed in the contract document. Rotation is by key name: put both public keys in `.env`, switch Laravel, remove the old one after 10 minutes.

### Where things stand (as far as this repository shows)

The code is on `main` (PR #8). **Not recorded anywhere:** whether the server reached `report`, whether Laravel built its part, whether the door is closed, whether `enforce` is on, and whether the two-account test was done. Check the server's `.env` and logs first.

### Not covered

- **Surveypointmaster** (the separate survey service on the same server, `~/projects/sambodhi/surveyPointMaster`) is untouched and **still public** with fixed keys; its `/process-sav` even prints the expected key on failure, and some endpoints open any file path or address sent. The developer decided (16 Dec) to secure the ETL backend first. The plan for it is in the spec, §9: reuse `service_auth.py` (it imports nothing from the app for this reason) with audience `surveypoint`.
- Laravel's own pages, served straight from MySQL, are not protected by this design.
- A note can be reused within its minute (no replay block).
- Open questions in the spec §14: the real Nimbli survey rule (owner, assigned, shared, parent account), whether anything reaches the backend without a login (shared report links, public surveys), whether viewers may generate PDFs (assumed yes).

## 20. Where AI is used: the complete list

The platform uses four kinds of AI: one **language model** (gpt-oss-120b on AWS Bedrock, Mumbai) for most things, **Google Gemini** for one separate feature, **translation services** for Hindi PDFs, and **Chronos** (a time-series model) for estimates. A small **embedding model** helps Nima's search.

**The rule in every row: the AI never produces a number anyone relies on.** Where an AI writes text that contains numbers, the number guard checks them.

### The language model (gpt-oss-120b on Bedrock)

All calls go through `app/llm/client.py`, ask for JSON in the prompt (never `response_format`), are validated, and are logged in `llm_calls` under the "purpose" shown. All count toward the daily token limit. With no key, an expired key or an error, every feature below keeps working without the AI part (except chat itself, which answers 503).

| Purpose | Feature | What the AI does | What it may not do | How it is checked | Turn off |
| --- | --- | --- | --- | --- | --- |
| `chat` | Nima (section 17) | Picks tools, writes queries (query mode), writes the answer | Produce numbers; reach another survey; change anything without approval | Number guard, place check, query trap checks, answer check, table fallback | No key = 503 |
| `route` | Nima | Picks which capability answers (only when there are two or more; today there is one) | — | Must name a known capability | Not called with one capability |
| `answer_review` | Nima | Checks an answer is complete, said the cautions, used the right figures | Change numbers | Unreadable verdict = answer passes | `PLATFORM_AGENT_REVIEW_ANSWERS=false` |
| `summarise` | Nima | Folds older chat turns into a running summary | — | Runs after the reply is sent | — |
| `report_summary` | Auto refresh PDF (section 16) | One summary paragraph | Invent numbers | Number guard; code-built fallback | `PLATFORM_LLM_REPORT_SUMMARY=false` |
| `dashboard_meaning` | Dashboard (section 13) | Suggests direction, theme, short name, kind, funnel order for unknown figures | See values; compute; order panels; write sentences; run at view time | Allowed values only; person and dictionary win | No key = defaults |
| `kpi_suggest` | Suggested KPIs (section 12) | Picks figure pairs, writes name and definition | Write formulas or numbers | Pair rules, value checks, at least 3 places | No key = 503 on that endpoint |
| `kpi_generate`, `kpi_prompt` | Generated KPIs, Ask with a prompt (section 12) | Picks which fixed calculations to run on which columns | Compute; invent columns | Columns checked against the data; code computes | No key = 503 |
| `kpi_template_match` | Template indicators (section 12) | Matches open template indicators to survey figures by name | See values | Kind and survey round checked in code; labelled "assistant"; person can override | No key = rule matches only |
| `save_choices` | Website and upload Save (sections 8, 10) | Names which column is district, state, year, indicator, for choices rules left open | Write numbers; invent columns | Same checks as rules; shown as "a guess" | `PLATFORM_SCRAPE_SUGGEST_CHOICES=false` |
| `feed_names` | Live feeds (section 9) | Picks, by number, which page chart title names a figure | Write its own titles | Only existing titles; nonsense names dropped; shown as a guess | `PLATFORM_SCRAPE_SUGGEST_NAMES=false` |

### Other AI

| Service | Feature | What it does | Safeguards | Turn off |
| --- | --- | --- | --- | --- |
| Google Gemini (`gemini-3.8-flash`, with Google Search) | AI data (section 18) | Returns a table for a typed request | Stored only in `gemini_*` tables, labelled as model output, never merged | No `GEMINI_API_KEY` |
| Google Cloud Translation v2 (Sarvam as fallback) | Hindi PDFs (section 14) | Translates sentences, names and notes | Numbers never sent as text to translate; every translation must keep the same numbers, else English stays; person corrections win | No `GOOGLE_TRANSLATE_API_KEY` / `SARVAM_API_KEY` |
| Amazon Chronos-3-mini (own CPU, own Python environment) | Predictive estimates (section 15) | Estimates the next two years' values with a range | Clamped; too-short, broken, irregular and outdated series refused; fixed sentences; never in the web process | `PLATFORM_FORECAST_ENABLED=false` |
| `intfloat/multilingual-e5-small` (local, optional) | Nima's search (section 17) | Turns text into vectors for meaning search | Only finds documents; keyword search otherwise | Don't install `requirements-rag.txt` |

### Where AI is deliberately not used

Every number on every screen; Dashboard findings and insight sentences; PDF report text; panel choice; KPI arithmetic; district matching; column matching in the merge (difflib, not AI); data quality scores; Auto refresh steps and checks; authentication.

### Not used any more

- **Claude** (Anthropic) was used for KPI generation until 9 Dec. Moved to gpt-oss because the Claude balance was low and production had no Claude key. The settings `ANTHROPIC_API_KEY` and `CLAUDE_MODEL` are left in `config.py` but unused; they can be removed.

### Costs and limits to watch

- Bedrock: the daily caps (100 questions per person, 5 million tokens per server) are the only cost control. Check `llm_calls` for usage by purpose.
- Google Translate: each text is paid once, then stored.
- Gemini: paced to 10 calls per minute.
- Chronos and the embedding model: free, but use CPU and memory on the server.

### How the code itself was written

This codebase was built by the developer working with an AI coding assistant (Claude Code). The `CLAUDE.md` file and the specs and plans in `docs/superpowers/` come from that way of working. You can keep using it: `CLAUDE.md` gives an assistant the full map of the code.

## 21. Database and migrations

### The database

- **Production: Postgres.** Locally, SQLite works if `PLATFORM_DATABASE_URL` is unset, but several features (JSONB, pgvector) are richer on Postgres. `migrate_sqlite_to_postgres.py` copies a SQLite database into Postgres (it never copies `dashboard_*` tables).
- The portal's own database (MySQL, called MYSQL-A) holds users, surveys and workspaces. This backend does not read it. Our `survey_id` **is** MYSQL-A's `survey.id`.

### Rules

- **Migrations are never applied automatically.** The app's startup migration call is commented out. A person runs `alembic upgrade head` (from `platform/backend/`) after reading each new migration. The developer never let tools apply migrations, local database included; the same caution is wise.
- **Generate** a migration after changing a table definition with `alembic revision --autogenerate -m "<message>"`. **Read it before applying**: autogenerate makes mistakes (one tried to drop the assistant's vector column).
- **Alembic deliberately ignores** tables starting `census_`, `hmis_`, `dashboard_`, `ds_` and `gemini_` (they are made by code or by hand), so autogenerate never drops them. That is why new dashboard tables use the prefix `dash_`. Changes to the ignored tables need hand-written migrations (as with the figures bundle).
- **Data moves go inside the migration** (developer's rule, 11 Dec): when existing data must be copied or filled in, the migration does it, checked and all-or-nothing, so `alembic upgrade head` is the only server step. No separate scripts to remember. Keep migrations self-contained (no imports from the app).
- A test checks there is exactly **one migration head**.

### The migration chain (oldest first)

| Revision | What it does |
| --- | --- |
| `e32fa9bdbdbf` | Baseline schema |
| `bb39d46500ab` | `datasets.survey_id` type fix |
| `0ab4a9fd2016` | `kpi_requests.survey_id` |
| `b32eb5b4e8f3` | Website Search tables (`scrape_scans`, `scrape_findings`) |
| `05f280b1545e` | Website warehouse (`web_tables`, `web_raw/clean/master`) and the id style for Website tables. Partly hand-written, one-way |
| `29f1437fff2d` | `web_tables.indicator_column` (long tables) |
| `f044ce7e1289` | Workflow engine tables |
| `a7c3e91b2d40` | Agent tables (conversations, messages, actions, `llm_calls`) |
| `b5d81f0c6e2a` | `agent_documents` (search; creates the `vector` extension on Postgres) |
| `6dfe003176a7` | Live feed columns on Website tables |
| `311b56f1f847` | Data fill: state and year on every `web_raw` row |
| `a7c3e91d4b20` | Drops notifications |
| `c91d2e7a5f30` | Dashboard tables (`dash_figure_meta`, `dash_config`, `dash_prepare_runs`, `dash_column_keys`) |
| `42103d6f5bfb` | `report_translations` (Hindi) |
| `5c2e8f1a9d47` | `clean_scores` |
| `a1476127a2c0` | `dash_kpis` (suggested and added KPIs) |
| `d7a3c51e9f20` | **Figures bundle**: rebuilds `dashboard_master` and `dashboard_state` and moves the data. Slow; stop the server first |
| `e0c701367a2e` | Upload tables |
| `b4d82f6e1a93` | Year columns widened for part years |
| `f3a91c7e2d54` | Forecast tables |
| `a9e4c2f71d38` | `metric_snapshots.period` widened for part years |
| `b7e2d4a9c163` | `survey_id` on jobs, scans, upload batches (authentication). **Required before the server starts** |
| `a6c3e9f1d28b` | `dash_template_matches` — **current head** |

To see where a database stands, run `alembic current`. The production server's state is not recorded in this repository; check it before deploying.

### What happens when a migration is missing

Most features degrade rather than crash: the Dashboard uses defaults, Hindi is refused, KPI suggestions answer 503 "apply the migration", quality scores are not saved, forecasts are not stored. Two exceptions: the **server will not start** without `b7e2d4a9c163`, and the merged tables refuse to work without `d7a3c51e9f20`.

### Main tables at a glance

| Group | Tables |
| --- | --- |
| Records and jobs | `datasets`, `jobs`, `sources`, `kpi_requests` |
| Census, HMIS | `census_raw/clean/master`, `hmis_raw/clean/master` |
| Website | `scrape_scans`, `scrape_findings`, `web_tables`, `web_raw/clean/master` |
| Uploads | `upload_batches`, `upload_files`, `upload_findings`, `upload_tables`, `upload_raw/clean/master` |
| Merged | `dashboard_master`, `dashboard_state` |
| Dashboard and KPIs | `dash_figure_meta`, `dash_config`, `dash_prepare_runs`, `dash_column_keys`, `dash_kpis`, `dash_template_matches`, `dash_forecast_runs`, `dash_forecasts` |
| Reports and quality | `report_translations`, `clean_scores` |
| Auto refresh | `workflows`, `workflow_runs`, `workflow_steps`, `metric_snapshots` |
| Nima | `agent_conversations`, `agent_messages`, `agent_actions`, `agent_documents`, `llm_calls` |
| Gemini | `gemini_fetches`, `gemini_raw/clean/master` |
| Generic links | `ds_<id>` (one per dataset) |

## 22. Testing

- **Over 2,000 tests** (pytest) in `tests/`, by feature folder. Run them from `platform/backend/` with the main environment after installing `requirements-dev.txt`.
- **Tests never touch the real database.** `tests/conftest.py` points the app at a throwaway SQLite file and staging folder before importing it. It also turns authentication off, turns the scheduler off, blanks the AI key, turns the AI save proposals off and turns forecasting off.
- **Tests never call the real AI.** A fake model is injected. A Dashboard test fails if any model call happens during a view.
- **Tests never touch the network.** Live feeds use recorded replies with tokens masked.
- **Markers** (`pytest.ini`): `browser` (needs Chromium; skipped when it cannot launch), `forecast` and `realmodel` (need the forecast environment).
- **The forecast worker's own test** runs only in the forecast environment, without the app's conftest: `venv-forecast/bin/python -m pytest --noconftest -m forecast tests/forecast/test_worker.py`.
- **Tests that guard rules** (do not delete them):
    - every endpoint has an access rule, and the portal guide lists every rule;
    - exactly one migration head;
    - nothing in the code deletes from S3;
    - no upload row in Website tables, and the reverse;
    - the portal guide's JSON examples match real replies (`tests/uploads/test_guide_examples.py`);
    - the Laravel test note decodes (`tests/auth/contract_vector.json`);
    - merged screens give the same answers with only a survey's own figures (`tests/merging/test_same_answers.py`).
- **End-to-end flows** are in `tests/e2e/`.
- **Real-model evaluation** of Nima: `scripts/run_agent_eval.py` (costs money; section 17).
- **Live test reports** in `docs/test-reports/`: a 40-site Website test (5 Nov: 15 of 19 reachable pages with data worked; bugs found and fixed) and an NFHS + HMIS end-to-end run (10 Nov: led to the long-table fix and exposed the district id clash).

The developer's practice was test-first: write a failing test, then the code, then a review.

## 23. Deployment and servers

### What runs where

- Everything is deployed on **AWS EC2**. The portal is at research.nimbli.ai; Apache forwards `/etl` to this backend (uvicorn). The app knows it lives under `/etl` (`root_path`).
- The browser never calls this backend directly. It calls Laravel's own `/etl-ingest/...` routes, and Laravel forwards each one to us. **Laravel maps routes one by one, not with a catch-all**, so any new backend address the browser needs (for example a picture or a download) needs a Laravel route too, or must be a signed S3 link.
- S3 bucket (shared with Laravel, same setting names): PDFs under `nimbli-reports/`, design pictures under `nimbli-reports/designs/`, uploads under `nimbli-uploads/`.
- The separate **Surveypointmaster** service (another Python app, its own repository) runs on the same server and database family.

### How a release has been made

1. Work happens on `test_main`.
2. Cut `release/prod-<date>` from `main`; cherry-pick every commit except those marked "(test_main only)".
3. Check: test suite green, one migration head, no test-portal files.
4. Pull request into `main`, merge (most recent: PR #8, `release/prod-17-dec-2026`).
5. On the server: back up the database (`pg_dump`), stop the backend, pull `main`, install requirements, apply migrations by hand, update `.env`, start, check.

For each release a plain-text list of endpoint changes was given to the Laravel team (example: `docs/api-changes-prod-09-dec-2026.txt`). Do the same for every change the portal sees. Keep `docs/frontend-guide.md` and `docs/dashboard-frontend-guide.md` in step with reply changes.

### The authentication release guide

`docs/deploy-guide-service-auth.md` (16 Dec) is the step-by-step server guide for the login check and everything released with it: figures bundle, uploads, part years, forecasts. **It is partly out of date:** it assumes `main` ends at PR #7 and the head migration is `b7e2d4a9c163`. `main` now holds PR #8 and the head is `a6c3e9f1d28b`. Its server steps (backup, migrations, `.env`, S3 bucket changes, signing keys, report mode, watching the log, closing the door, enforce) still apply; whether any were carried out is not recorded.

Important points from it:

- **Stop the backend before migrating**: `d7a3c51e9f20` rebuilds the merged tables and holds a lock.
- **S3 bucket** (checked 17 Dec): it allowed only GET/HEAD from browsers, and anyone could list and open everything. The guide adds a browser POST rule for uploads, **denies outsiders on `nimbli-uploads/` and `nimbli-reports/`**, and turns off public listing. The rest of the bucket stays public because the portal may show pictures from it. A separate private bucket is the cleaner long-term answer.
- `.env` on the server: `PLATFORM_AUTH_MODE=report` first (never `off`), the public key, `PLATFORM_API_DOCS=false`, `PLATFORM_FORECAST_PYTHON`.
- Full rollback: restore the backup. A migration downgrade loses data.

### Server needs

- Python environment with `requirements.txt`.
- Chromium for Playwright (Website browser mode and PDF reports).
- Optional `venv-forecast` (Python 3.12) for estimates.
- Optional `requirements-rag.txt` and Postgres `vector` extension for Nima's meaning search.
- Outbound internet (Website tab, Bedrock, Google Translate, Gemini).
- Memory: a browser Search uses 0.5–1 GB; a forecast run about 0.75 GB; they can overlap.

### Maintenance scripts (`scripts/`)

| Script | What it is for |
| --- | --- |
| `make_service_keys.py` | Make a signing key pair for Laravel's notes |
| `fix_district_ids.py` | Report (default) or fix (`--apply`) data saved before the 8 Dec district id fix |
| `forecast_setup.py` | Download the Chronos model once |
| `forecast_backtest.py` | Check estimate accuracy for a survey |
| `build_design_previews.py` | Re-make the report design pictures after a layout change |
| `build_report_designs.py` | Extract design artwork from Sambodhi's HTML templates |
| `build_district_shapes.py` | Build the district map shapes |
| `generate_agent_tests.py`, `run_agent_eval.py`, `list_agent_questions.py` | Nima evaluation |

**Maintenance scripts never call the web API** (only Laravel can make notes); they run inside their own process.

### Things that will hurt on a server

- Editing code with `--reload` restarts the server and fails running jobs.
- A second server process on the same database fails running jobs and starts a second scheduler.
- An expired Bedrock key silently switches off every AI suggestion and makes Nima answer 503.
- Missing `b7e2d4a9c163` = the server does not start.

## 24. Decisions log

Decisions made by the developer (or with the client and CEO), newest first. "Author's call" items, chosen by the builder and accepted without objection, are in the specs. Reopen any of these only with a reason.

| Date | Decision | Why |
| --- | --- | --- |
| 23 Dec | A sector holds any number of independent data, one per upload, each with its own dashboard, estimates and links (`sec_data`) | Developer: the dashboard follows the data uploaded, not the sector (section 28) |
| 21–22 Dec | Sector insights for any sector's uploaded files, as a module of this backend (`/sectors`, its own `sec_*` tables); dashboard and estimates appear with **no human review**; estimates by a contest of three methods on the sector's own data; what-if through exact arrows first, pattern arrows only forward along a results chain; three tables only, builds are ordinary jobs | Client: multi-sector, isolated, decisions on which factor to work on; nobody available to approve (section 28) |
| 17 Dec | KPIs page follows each survey's data; template matches shown at once, labelled, correctable; Compute filled with the 227 template indicators from this survey | Website/upload surveys saw "unavailable" everywhere |
| 16 Dec | Authentication by a note signed by Laravel (EdDSA), three locks, Laravel decides survey access; ETL backend only, Surveypointmaster later | The backend was open to the internet |
| 16 Dec | Uploaded tables with the same name but different states are different tables | Bihar and UP teams' files replaced each other |
| 15 Dec | Save without forms: rules first, AI only for open choices, guesses shown as guesses, the admin always presses Save | "A permanent headache" |
| 15 Dec | Years kept as written; calendar and financial years never mixed; part years never compared | Files from 2000, "till April" years |
| 14 Dec | Chronos-3-mini on our own CPU, chosen over small; estimates shown as "not a certainty"; findings by fixed sentences | Backtest evidence; client clarity |
| 14 Dec | Uploads: files straight to S3, background reading, own tables (`upload_*`), figures `upload_<table>_<figure>`, nothing ever deleted from S3 | No server load; keep uploads apart from Website |
| 14 Dec | Nima says "not included in this survey" and nothing more when data is missing | A Website-only survey gave a misleading answer |
| 11 Dec | Merged tables get fixed columns plus one `figures` bundle (only `dashboard_master` / `dashboard_state`) | The 1,600-column limit would block every survey |
| 11 Dec | Data moves happen inside migrations | "I won't remember what needs to be made on server" |
| 10 Dec | Security and per-survey access are the top priority | Open API found |
| 9 Dec | Suggested KPIs become real Dashboard figures; all KPI AI moved from Claude to gpt-oss | Safer than free text; Claude balance low |
| 9 Dec | Report design pictures as signed S3 links | Laravel maps routes one by one |
| 8 Dec | Nima query mode (model writes a checked read-only query); `method` field never shown to users; fix classes of problems, not single questions | Fixed look-ups failed on new questions |
| 8 Dec | Hindi through Google Cloud Translation, Sarvam as fallback | Developer supplied a Google key |
| 8 Dec | District ids that clashed become state × 1000 + district | 11 pairs of districts shared ids |
| 4 Dec | Hindi reports; language in the request; Sarvam chosen first | State officials read Hindi |
| 3 Dec | Reports printed by headless Chrome, stored on S3, four Sambodhi designs, theme filter narrows cards, Sambodhi logo, "a report means insights already" | PDFs disagreed with the Dashboard |
| 3 Dec | ApexCharts and Leaflet instead of ECharts | Developer's choice |
| 2 Dec | The Dashboard moves to the backend; findings first; one dashboard per survey; AI for suggestions only; Laravel builds no custom charts | Laravel's dashboard showed wrong and meaningless numbers |
| 2 Dec | Indicator dictionary and derived rates; Meghalaya's post-2011 districts added | Meghalaya demo on 3 Dec |
| 2 Dec | Auto refresh notifications removed | The portal reads runs |
| 1 Dec | `test_main` is the development branch; the test portal never reaches deployment | The real portal is Laravel's |
| 1 Dec | The assistant is named Nima | — |
| 30 Nov | Nima on LangGraph and the OpenAI SDK; no checkpointer until survey creation | Base for future flows |
| 30 Nov | No AI-assistant signature lines in commits | The developer pushes the work as their own |
| 29 Nov | Partners hidden for now (no endpoint takes `partner_id`) | White-label later |
| 25 Nov | Live dashboards: learn each feed once and replay, browser as automatic fallback; generic flow for a functional team | Client's ABDM/NHA dashboards |
| 25 Nov | Nimbli is the default partner | One shared deployment |
| 23 Nov | Auto refresh as a fixed runner plus scheduler; AI only at the edges; one shared deployment for all partners | Reliability; white-label |
| 19–23 Nov | gpt-oss-120b on Bedrock Mumbai; RAG + tools, no fine-tuning; pgvector with Hugging Face embeddings; nothing changes without approval; the model never produces a number | Argued with the client and CEO |
| 12 Nov | Scrape almost any address: robots.txt ignored by default, browser-like requests, retries in the browser; CAPTCHAs, logins, IP rotation and bad certificates reported, not defeated | Public government data should not be blocked by politeness rules |
| 5 Nov | Website data gets raw/clean/master layers and merges like Census/HMIS; state and year chosen at Save; one tick box per Website table; Website tables get UUID external ids | Website data must reach KPIs and the Dashboard |
| 4 Nov | Focus only on the Website flow; the full database redesign (`docs/data-platform-redesign.html`) is parked | Too much at once |

## 25. Known gaps, open items and traps

### To check first after taking over

1. **The production database's migration state** (`alembic current`). The head is `a6c3e9f1d28b`.
2. **The authentication rollout stage** on the server (`PLATFORM_AUTH_MODE`, the access log), and whether Laravel sends notes.
3. **The S3 bucket settings** (deploy guide step 7).
4. **The Bedrock key** is long-term (`ABSK…`) and working.
5. **Chromium** is installed on the server (if not, reports use the simple fallback and the Website browser mode is off).
6. **The forecast environment** exists and `PLATFORM_FORECAST_PYTHON` is set.
7. **Translation key** (`GOOGLE_TRANSLATE_API_KEY`) if Hindi reports are wanted. The Google key was once pasted into a chat in plain text; it was advised to restrict it to the Translation API and rotate it.

### Open work, roughly by importance

| Item | Where it stands |
| --- | --- |
| Authentication rollout: Laravel note maker, a week in `report`, close the door, `enforce`, remove Nima's `user_id` | Code done; server steps not recorded |
| Two-account test of the portal's survey access | Not done (probing the live site was not allowed) |
| Surveypointmaster security (public, fixed keys, prints its key, opens any file path) | Untouched; plan in the auth spec §9 |
| Nima: change the code default from `lookups` to `query` (production already runs `query`) | Small follow-up |
| Nima: thumbs up/down on answers | Agreed for the to-do list, not built |
| Laravel portal screens for: uploads, Save without forms, the new KPIs tabs, template corrections, Looking ahead, Hindi, design pictures | Guides written; portal work status unknown |
| Laravel's Merged Data page with only a survey's own figures | Assumed fine, not confirmed |
| Remove the simple reportlab PDF fallback | Once Chromium is confirmed on the server |
| Remove the old `POST /ingest/upload` | Once the portal uses the new uploads |
| Native-speaker check of the fixed Hindi wording | Not done |
| Template matching quality (survey 1: 13 of 115 NFHS figures matched) | Known weakness |
| Partner (white-label) support: partner checks, partner columns on older tables, real Nimbli partner id | Hidden; planning notes only |
| Survey creation and monitoring flows (new Nima capabilities, new workflow type, LangGraph checkpointer) | Planned, not started |
| Official reference values for "reported only" figures (for example SRS infant mortality) | Open question |
| Live feeds: snapshot pruning, UTC financial-year boundary, India total from the site's own figure | Deferred minors |
| Power BI: fetching rows beyond the first 500; values behind dashboard filters | Not built |
| OCR for scanned PDFs and pictures | Not built |
| Unused settings `ANTHROPIC_API_KEY`, `CLAUDE_MODEL`, `job_workers` | Can be removed |
| Old portal bug: the URL tab treated a 202 as "Network error", which could cause duplicate Saves | Portal side; not recorded as fixed |
| Existing surveys' Website figures saved before the 15 Dec year rules, and old page-by-page PDF saves | Left as they were |

### Traps (read before changing anything that touches numbers)

- **Census repeats on every HMIS row after the merge.** Sum Census once per place. Always aggregate through `kpi/aggregation.py`. Getting this wrong gave a 4.4 billion India population.
- **HMIS periods are cumulative.** Never add them. That gave 94.4 million live births instead of 19 million.
- **Never average district percentages** where a total ÷ total formula exists (5.37%, not 6.14%).
- **Never add rates across places or states.** Never add live-feed districts into a state value.
- **Match districts within their state.** Names repeat across states.
- **`unique_id` is the join key**, not any source's own code. New districts get state × 1000 + district.
- **Flagged values** (over 100%, negative counts) stay in totals and leave rankings and findings. This is intentional.
- **Years:** compare only years of the same kind; never compare a part year.
- **Use `merging/figure_kinds.py`**, never test whether a name starts with `web_`.
- **Website and upload tables can share an internal id**; pair by kind and id.
- **The merged tables are read and written only through `merging/store.py`.**
- **The router order matters**: merge routes before dataset routes.
- **New endpoint = new access rule** (and a row in the portal guide §11).
- **New dashboard tables use `dash_`**, never `dashboard_` (Alembic ignores that prefix).
- **Never send `response_format`** to Bedrock.
- **Never import torch or Chronos in the app**; the forecast worker must not import the app.
- **Never add an S3 delete.**
- **AI must never produce a number.** Any new AI feature must pick names or choices only, with code checking every answer and computing every value.
- **The design specs are history.** Several were overtaken by later work (column limit, financial years only, ECharts, Claude for KPIs, straight-line projections, the never-built cross-source KPIs spec). When a spec and `CLAUDE.md` disagree, `CLAUDE.md` and the code are newer.

### Local surveys used during development

Handy for reproducing issues on a copy of the developer's local database (numbers are local, not production):

- **Survey 101**: Census + HMIS 2019-20 (the main test survey for numbers and Nima).
- **Survey 102**: ABDM + NHA + meghealth.in, Website and live feeds only (the 3 Dec Meghalaya demo). It still holds 7 older unmerged table copies, because Website tables have no delete endpoint.
- **Survey 5**: HMIS + Website. **Survey 4**: Meghalaya (Hindi report test). **Survey 5487**: the survey whose fixes are named in `CLAUDE.md` (9 Dec).

## 26. Where to find the other documents

All paths are inside `platform/backend/`.

### Guides kept up to date

| Document | For |
| --- | --- |
| `CLAUDE.md` | The full technical map of every module |
| `docs/frontend-guide.md` | The Laravel team: every endpoint, request and reply, including uploads (§1a), Save without forms (§10), authentication (§11), KPIs (§22, §27, §28) |
| `docs/dashboard-frontend-guide.md` | The Laravel team: drawing the Dashboard |
| `docs/laravel-dashboard-guide.md` | A further Laravel dashboard guide (not yet committed at handover) |
| `docs/reading-merged-tables.md` | SQL examples for the merged tables |
| `docs/service-auth-contract.md` | The Laravel team: the signed note contract and a test note |
| `docs/deploy-guide-service-auth.md` | Server steps for the authentication release (partly out of date, section 23) |
| `docs/api-changes-prod-09-dec-2026.txt` | Example of a per-release changes list for the portal |

### Design specs and build plans (`docs/superpowers/specs/`, `docs/superpowers/plans/`)

| Date | Spec | Section here |
| --- | --- | --- |
| 3 Nov | `website-tab-design` | 8 |
| 5 Nov | `website-warehouse-design` | 8 |
| 12 Nov | `cross-source-kpis-design` (**never built**) | 12 |
| 23 Nov | `etl-agent-design` | 16, 17 |
| 25 Nov | `live-dashboard-sources-design` | 9 |
| 30 Nov | `agent-langgraph-design` | 17 |
| 1 Dec | `state-reports-design` | 14 |
| 2 Dec | `analysis-quality-pass-design` | 13 |
| 2 Dec | `dynamic-dashboard-design.html` | 13 |
| 3 Dec | `filtered-themed-reports-design` | 14 |
| 3 Dec | `report-insights-design` | 14 |
| 4 Dec | `clean-quality-score-design` | 18 |
| 4 Dec | `report-languages-design` | 14 |
| 8 Dec | `nima-query-design` | 17 |
| 9 Dec | `kpi-suggestions-design` | 12 |
| 9 Dec | `report-design-previews-design` | 14 |
| 11 Dec | `dashboard-figures-bundle-design` | 11 |
| 14 Dec | `file-uploads-design` | 10 |
| 14 Dec | `predictive-estimates-design` | 15 |
| 15 Dec | `save-without-forms-design` | 8 |
| 16 Dec | `service-authentication-design` | 19 |
| 17 Dec | `dynamic-kpis-design` | 12 |
| 17 Dec | `dynamic-compute-indicators-design` | 12 |

Each spec file name starts with `2026-` and its date. Each plan has the same date and topic.

### Other files

| File | What it is |
| --- | --- |
| `docs/test-reports/` | Two live test reports (5 and 10 Nov) |
| `docs/data-platform-redesign.html` | A parked proposal (one row per number, `observations` table). Not approved; do not revive unless asked |
| `context_server_architecture_whitelabel_also.md` | Saved conversation on white-labelling Nimbli on one EC2 deployment |
| `platform/README.md` | The original long design document; parts are out of date |
| `API_TESTING.md`, `CODE_MAP.html` | Early notes and a visual code map from the first days |

## 27. Glossary

| Word | Meaning |
| --- | --- |
| **Survey** | A project in the portal. Its number (`survey_id`) ties all its sources together. Same as the portal's `survey.id` |
| **Source** | Where data comes from: Census, HMIS, a web page, a live dashboard, an uploaded file |
| **raw / clean / master** | The three layers every source passes through: as found, tidied, matched and usable (section 5) |
| **Merge** | Joining a survey's sources on district (and year) into the merged table |
| **`dashboard_master`** | The merged table: one row per district (and year) for every survey, figures in one bundle |
| **`dashboard_state`** | Merged state rows from live feeds (the sites' own state figures) |
| **Figure** | One measure in the merged data (a column inside the bundle), such as institutional delivery % |
| **Figures bundle** | The single `figures` column holding name → value in the merged tables (section 11) |
| **Card** | A headline figure at the top of the Dashboard |
| **Finding** | A fixed-rule observation on the Dashboard ("Patna stands out…") |
| **Panel** | One chart or table on the Dashboard |
| **Configure** | Per-survey Dashboard settings that apply to everyone |
| **Stable key** | An id for a figure that survives renames, used to store settings |
| **Crosswalk** | The district master list (`district_crosswalk.tsv`) |
| **`unique_id`** | A district's id; the join key across sources |
| **Post-2011 district** | A district created after Census 2011; has no Census match or map shape |
| **HMIS** | Health Management Information System: the Health Ministry's monthly facility reports |
| **Cumulative period** | HMIS periods (Apr–Jun, Apr–Sep, Apr–Dec, Apr–Mar) that contain each other; never add them |
| **Part year** | A year that is not complete, written like "2024 (till April)" |
| **NFHS** | National Family Health Survey (household survey; rounds NFHS-4, NFHS-5) |
| **SRS** | Sample Registration System (official vital rates) |
| **Live feed** | A data request behind a live dashboard chart, learned once and replayed |
| **Snapshot** | One dated copy of a live feed's values |
| **Website table** | A table saved from the Website tab (`web_tables`) |
| **Uploaded table** | A table saved from an upload (`upload_tables`) |
| **Staging** | The temporary folder holding a Search's or upload's findings until Save |
| **Finding (Website)** | Something a Search found: a table, file, text or a block |
| **Job** | A background task with an id the portal polls |
| **Workflow / Auto refresh** | A saved, scheduled pipeline per survey |
| **Run** | One execution of a workflow |
| **Nima** | The chat assistant |
| **Capability** | A plug-in area of Nima (today only ETL) |
| **Pending action** | A change Nima proposed that waits for a person's approval |
| **Number guard** | The check that every number in AI-written text appears in the data given to it |
| **Query mode / lookups** | Nima's two ways of reading data (section 17) |
| **Template indicators** | Sambodhi's 227 report-template indicators |
| **Coverage** | How a template indicator is filled in this survey: recipe, matched, proxy, not in survey, unavailable |
| **Recipe** | A fixed formula for a template indicator |
| **Derived rate** | A rate built from two figures of the same source (for example deaths per 1,000 deliveries) |
| **Flag** | A warning on a value: over 100%, negative, reported only, low coverage |
| **Estimate** | A Chronos forecast with a likely range |
| **Signed note** | The short-lived JWT Laravel sends with every call (section 19) |
| **Partner** | A white-label client; Nimbli is the default. Hidden for now |
| **Bedrock / Mantle** | Amazon's AI model service; Mantle is its OpenAI-compatible address |
| **gpt-oss-120b** | The language model behind Nima and the other AI suggestions |
| **Chronos** | Amazon's time-series model used for estimates |
| **Laravel / the portal** | The website people use (research.nimbli.ai), built by another team |
| **MYSQL-A** | The portal's database (users, surveys, workspaces) |
| **Surveypointmaster** | A separate survey service on the same server, not part of this repository |
| **`test_main`** | The development branch, with the local test portal |
| **Test portal (`/ui`)** | A plain local page for trying features; never deployed |

---

## 28. Sector insights

### What it is

A new section of Nimbli for **any sector** (health, education, agriculture…). A person creates a
sector in the portal and uploads Excel/CSV files whenever they like. Every upload is a **data** of its own
(a heading in the sector's list) and at once has its own dashboard: trends, rankings,
maps, a total's parts, fixed-sentence insights and estimates of the coming years with ranges.
It also answers what-ifs ("cut haemorrhage deaths 30%: what happens to maternal deaths?") and
"which factor to work on".

Spec: `docs/superpowers/specs/2026-12-21-sector-insights-design.md`. Plan:
`docs/superpowers/plans/2026-12-22-sector-insights.md`. Portal guide: `docs/sectors-frontend-guide.md`.
Sample file the client sent: `ihme_data.xlsx` (IHME maternal causes of death, India + 31 states,
2010–2023), copied into `tests/sectors/fixtures/`.

### How it is built (21–22 Dec)

- **No human review, anywhere** (client's constraint): the system reads every file by itself and
  shows what it decided in "How we read your data" (`GET /sectors/{id}/data/{data_id}` → `summary`).
- **A module of this backend** (developer, 22 Dec: a separate app was over-engineering):
  `app/modules/sectors/`, routes under `/sectors`, its own tables `sec_sectors`, `sec_data`,
  `sec_files`, `sec_values` (migrations `c5d8e2a7f914`, `e8b3f6a1d942`), files stored by the uploads module, builds run as
  ordinary jobs (`sector_build`) on the single forecast worker, chronos through the forecast runner.
- **Laravel owns sectors and access**: the usual note names a `sector` (with `survey: null`)
  instead of a survey (`docs/service-auth-contract.md` §7).

- **Any shape of sheet, formulas, All India** (23 Dec; spec §5.15–5.17): `shape.py` makes any layout plain first, the
  assistant is shown a sheet's first rows only when the rules aren't sure, months become years, and what can't be read is
  said above the dashboard. Totals in separate columns, products and weighted indexes are found (`formulas.py`). India is
  worked out from ≥ 25 states when the files have none, and says so (`national.py`). Not done: several tables in one
  sheet, counting survey answers (one row per person), a monthly trend.
- **Each data stands alone** (developer, 23 Dec): a dashboard follows the data uploaded, not the sector. One
  upload = one data; files that belong together go in one upload (relations are only looked for inside one
  data). Until 23 Dec all of a sector's files made one dashboard; the migration turned that into its first data.

### How a build works (`app/modules/sectors/pipeline.py`)

Every upload, delete or rebuild queues a build of that one data, from all its own files:
1. **Read** (`reading.py`, `figures.py`): header rows below titles, layouts (long / wide by year /
   matrix), column roles, low/high bounds, derived columns ("Change 2010–23"), units (a fraction
   of 1 is shown ×100 as %). Sheets that only repeat another sheet's numbers are skipped as views
   (the sample keeps only "Data"). Tables the rules can't read with confidence (two header rows,
   the same figure/place/year twice with different numbers) are skipped with the reason. A figure
   belongs to the data, not a file; the newest upload wins where two files overlap.
2. **Unusual years** (`unusual.py`): years where most series dip and bounce back (2020–2021 on the
   sample) are shaded on charts and never used for estimates. Files that share no figure are judged
   apart, so a second file without the dip can't hide it in the first. The spec's starting rule was tuned
   on the sample (the module's docstring says how and why).
3. **Exact "sum" arrows** (`arrows.py`): totals that equal the sum of parts on ≥ 99% of rows (the
   10 causes add up to "Maternal disorders").
   Then the **assistant** (`assistant.py`) reads the figures' names, never their values: which step of
   the results chain each is on, whether higher or lower is better, and which category is part of
   which. Code checks every answer; answers are kept, so rebuilds don't ask again. With them come the
   other exact links: **contains** (a part of a bigger total whose rest isn't in the file) and
   **ratio** (a rate from two counts). If the assistant is down, the build still finishes and an hourly
   check (`repair.py`) rebuilds the data later, at most every 6 hours.
   Last come **pattern** arrows (`patterns.py`): figures with no arithmetic between them that moved
   together in past years (more hospital births, fewer deaths). Only from an earlier step of the
   results chain to a later one, only where at least 8 places share 6 years, only when four tests on
   the data pass and the assistant knows a way one can affect the other. Always worded as a
   pattern, never as proof. A file whose figures are all on one step (the sample) has none.
4. **Estimates** (`estimates.py`): per figure, three methods compete from five start years:
   the trend of all years (recent years counting more, starting from the latest value), the same
   trend slowing down, and chronos-3-mini. Recent years also count more when picking the winner. A place
   whose estimate leaves its own recent path is marked "less certain". The winner estimates up to two years past the
   current year; ranges = estimate ± the 80th percentile of its misses (they held 79.6% of the
   time on the sample). A total's estimate is the sum of its parts' (unless it has newer data).
5. **Save**: all numbers under the build's job id, then the data switches to it in one commit
   and the previous numbers are deleted. The dashboard keeps showing the previous build meanwhile.

### The dashboard (`dashboard.py`)

Under `/sectors/{id}/data/{data_id}`: `GET /filters`, `POST /view`, `GET /export.csv`. Panels use
the survey Dashboard's format and chart builders, so the portal's existing chart box draws them;
map outlines are the Dashboard's own (`GET /dashboards/maps/{name}.geojson`).

### What-if and which factor (`whatif.py`, `levers.py`, `web.py`)

- `POST …/what-if`: change up to 5 figures at a place; the links carry the change on for
  today and the estimate years. Sample: 30% less haemorrhage in Bihar takes maternal deaths from
  0.390% to 0.353% of all deaths. No model runs.
- `POST …/levers`: the figures behind a chosen one, ranked by what they would gain at the pace
  the best quarter of places managed; with a goal, the pace each would need and whether any place has
  ever moved that fast.
- `GET …/web`: every link, as a table.

### Where it stands

- **Stage 1 built (22 Dec)**: sectors, upload, reading, unusual years, sum arrows, estimates,
  dashboard, insights, CSV, guide. Not yet deployed: needs migrations up to `e8b3f6a1d942` applied and
  Laravel's screens and `/etl-ingest/sectors/...` routes.
- **Stage 2 built (22 Dec)**: the assistant's answers, "contains" and "ratio" arrows, the what-if,
  levers and goals, the `web` table. No new migration.
- **Stage 3 built (22 Dec)**: pattern arrows, used by the what-if, levers and the `web` table. No new
  migration. Checked on a made-up sector only: no real file with several steps of the chain yet.
- **Open**: the unusual-year rule
  was tuned on one file (2020 cleared the 60% bar at 65%).
