# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository layout

Two separate projects share this repo:

- **`platform/backend/`** — the active codebase: a FastAPI data ingestion and analytics platform for Indian health and demographic data (Census 2011, HMIS, data.gov.in, NFHS). Almost all work happens here. `platform/README.md` is the long-form design doc, but parts of its API table are out of date (see below).
- **Root `run_pipeline.py` + `requirements.txt`** — the older standalone ETL. It imports an `etl/` package (`etl.extract`, `etl.transform`, …) that is **not committed**, so it cannot run from this checkout. The root `venv/` holds only that pipeline's dependencies (pandas, requests, pypdf…), not FastAPI. `app/constants/state_aliases.py` and the `data_gov_in` connector were carried over from that `etl/config.py`.

## Commands (run from `platform/backend/`)

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt   # Windows: .venv\Scripts\python.exe
.venv/bin/python -m uvicorn app.main:app --reload --port 8000       # API docs at http://127.0.0.1:8000/docs
```

- Tests (pytest) cover the Website tab only: `.venv/bin/pip install -r requirements-dev.txt`, then `.venv/bin/python -m pytest`. `tests/conftest.py` points the app at a throwaway SQLite file and staging folder before importing it, so tests never touch the real database. No linter or formatter config exists.
- Config comes from env vars or `platform/backend/.env` (see `.env.example`). Settings use the `PLATFORM_` prefix (e.g. `PLATFORM_DATABASE_URL`), except `ANTHROPIC_API_KEY`, `CLAUDE_MODEL`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_RPM`, which are unprefixed. With no `PLATFORM_DATABASE_URL`, the app uses SQLite at `data/warehouse/platform.db`.
- Ingesting data.gov.in sources needs `DATA_GOV_IN_API_KEY`; the public sample key gets rate-limited (429/502) almost immediately.
- The app sets `root_path="/etl"` because it is deployed behind a proxy under `/etl`.

### Migrations (Alembic)

- `init_db()` has `run_migrations()` **commented out**, so the app does not migrate on startup. Schema changes are applied by hand.
- Generate a migration after changing an ORM model: `alembic revision --autogenerate -m "<message>"` (run from `platform/backend/`). Apply it with `alembic upgrade head`.
- `alembic/env.py` reads the DB URL from app settings (`alembic.ini`'s `sqlalchemy.url` is intentionally blank). Its `include_object` hides tables starting with `census_`, `hmis_`, `dashboard_`, `ds_`, `gemini_` (the `gemini_*` tables are created with raw SQL in `ai_data/store.py`) so autogenerate doesn't drop them. Still read every generated migration before applying it.

### Standalone scripts (also in `platform/backend/`)

- `extract.py <url-or-file> [--type api|file|web|auto] [--clean]`: one URL in, one CSV out, without the server. `census://districts?state=10` for Census.
- `fetch_census_by_state.py --states 11,30 --level subdistrict`: resumable per-state Census pull (one CSV per state).
- `build_census_levels.py`: derives India and state rows by summing districts (the Census API has no state level) and checks the national total of 1,210,854,977.
- `rebuild_hmis_raw.py --last 5 [--dry-run|--truncate]`: rebuilds `hmis_raw` from cached `.xls` files. This only works if `PLATFORM_DELETE_SOURCE_FILES_AFTER_INGEST=false`, because the default deletes downloaded payloads after ingest.
- `migrate_sqlite_to_postgres.py [--replace]`: copies the SQLite DB into Postgres.

## Backend architecture

### Module structure
- `app/main.py` only builds the app. Every endpoint lives in `app/modules/<section>/` (`router.py`, `service.py`, `schemas.py`).
- `app/routes/__init__.py` combines all routers, and **the order matters**: `merging` (prefix `/datasets`, with static `/datasets/merge` paths) must be included before `datasets` (`/datasets/{dataset_id}`), or "merge" gets read as a dataset id.

### Two storage models (the key thing to understand)
1. **Per-dataset tables `ds_<id>`.** Generic connectors (`rest_api`, `data_gov_in`, `csv_excel`, `html_table`) write each ingest to its own table through `crud/dataset.py`. Each stage (raw → clean → master) creates a *new* `Dataset` row, linked to its inputs through `parent_ids`, with `notes` as the audit trail.
2. **Shared warehouse layer tables**, one table per stage, holding many ingests stacked together:
   - `census_raw/clean/master`: wide, one row per area. Grain differs by `level`; geography columns that don't apply to a level are NULL (`census_warehouse/schema.py`).
   - `hmis_raw/clean/master`: one row per place per reporting window (`WIDE_INDEX`), indicators as columns. The connector parses each report long (`parse_report_long`) and folds it back with `to_record_rows`. The "long" wording in `hmis_warehouse/schema.py`'s docstring predates this.
   - `dashboard_master`: the merge output.
   - `gemini_fetches/raw/clean/master`: long, one value per row. Kept completely separate from the official data.

   The `Dataset` row stays the unit of provenance. Layer rows are stamped with `_dataset_id`, `_ingested_at` and `survey_id`.

**`survey_id`** is what ties sources together. Re-fetching with the same `survey_id` **replaces** that survey's rows in the layer (`crud/warehouse_survey.py`, `dataset_crud.clear_survey`); a new `survey_id` adds a separate set. Census and HMIS fetched under the same survey describe the same places, and `merging/survey.py` joins their **master** layers (never raw/clean, which would multiply rows) into `dashboard_master`.

`/warehouse/{connector}/...` is one generic router. Each connector (`census`, `hmis`) supplies a `service` and `schema` module with the same function names (`summary`, `build_clean`, `build_master`, `export_layer`, `is_layer_table`, `RAW/CLEAN/MASTER`). To add a warehouse connector, follow that interface and register it in `_CONNECTORS` in `modules/warehouse/router.py`.

### Ingestion
- Connectors live in `modules/ingestion/connectors/`. Each returns an `IngestResult` (DataFrame + provenance). API, file, and HTML code paths deliberately share nothing.
- `detector.py` picks a connector using a fixed priority order (official API → downloadable file → raw JSON → HTML table → JS-rendered page). A page that links to a CSV counts as a file source.
- `POST /ingest/fetch` → `ingestion/service.run_fetch` routes by host. `censusindia.gov.in` streams chunks into `census_raw` and skips the full cleaning pass to keep memory flat. `hmis.mohfw.gov.in` crawls the HMIS file tree (`hmis_reports.py`; the `.xls` files are really HTML tables). Everything else goes to a `ds_<id>` table and gets a cleaned copy.
- `dynamic_site` (Playwright) is a stub that raises an error.
- Sources are rows in the `sources` table, seeded on startup from `modules/sources/seed_sources.json`. Adding a source means adding a JSON entry, not code.

### Background jobs
Long work (fetches, HMIS crawls, merges, source runs) is never done inside a request. Endpoints call `jobs/service.enqueue(...)` and return 202 with a job id; clients poll `GET /jobs/{id}`. Jobs run on a `ThreadPoolExecutor(max_workers=2)` hard-coded in `jobs/service.py` (the `job_workers` setting exists but is never read). The cap also limits load on government APIs. Each job opens its own DB session. Job types are dispatched by string in `jobs/service._run` (`source_run`, `source_run_all`, `fetch`, `merge`, `merge_clean`, `hmis_crawl`). An HMIS crawl creates one child job per branch, recorded in `result["children"]`; `jobs/lineage.py` follows that tree back to datasets. On startup, `reap_orphaned_jobs` marks interrupted jobs as failed.

### KPIs: LLMs never compute numbers
There are three KPI surfaces, all deterministic at execution time:
- `constants/kpi_catalog.py` + `.tsv`: the report template's 227 indicators. The TSV holds the template text; `FORMULAS` in Python says how to compute each one. An indicator with no formula is reported `unavailable` rather than guessed.
- `constants/dashboard_kpis.py`: a fixed set of 28 dashboard cards (KPI-01..KPI-28).
- `kpi/dynamic.py` and `kpi/claude_client.py`: Claude proposes specs through structured output (`messages.parse()` with Pydantic models; forcing a tool call returns 400 on current models). The backend checks every column name against the real frame and does the arithmetic in pandas or `analytics/service.run_computation`, which accepts only a fixed vocabulary of operations. Claude never sees the DB or writes SQL.

**Aggregation rule (`kpi/aggregation.py`)**: Census values repeat on every HMIS period row after the merge, so a census column must be summed over one row per place, while an HMIS column is summed over all rows. Ignoring this once produced an all-India population of about 4.4 billion. Every KPI surface must aggregate through this module.

### Geography and semantic matching
- `constants/district_crosswalk.tsv` is the district master. Look districts up **scoped to the state**, because names repeat across states (Aurangabad, Bilaspur, Balrampur). `unique_id` is the join key, not source-specific codes.
- `constants/canonical_fields.py` lists column-name aliases. `merging/semantic.py` matches column names deterministically with difflib in three tiers (exact alias = 1.0, fuzzy canonical, raw fuzzy capped at 0.8). To teach it a new alias, extend the dictionary instead of editing the code.
- `constants/hmis_indicators.tsv` maps HMIS prose labels to short codes, matched on a normalised label.

### Gemini (`modules/ai_data/`)
`POST /ai-data/fetch` asks Gemini (REST via `requests`, with Google Search grounding) for a table. The output is labelled as model output and stored **only** in `gemini_*` tables. It never goes into the census/HMIS warehouse, `datasets`, or `dashboard_master`.

### Website tab (`modules/scraping/`)
`POST /scrape/scan` reads one page plus the files it links to. It runs in the background as job `scrape_scan`. Plain HTTP first; a JavaScript page (`render`: `auto` / `always` / `never`) is then opened in headless Chromium (`discover_browser.py`).
- **What it collects:** tables, embedded JSON, linked files and page text.
- **Staging:** everything found is held in `data/scrape_staging/<scan_id>/` (Parquet per table), with a row per finding in `scrape_findings`.
- **Save:** `POST /scrape/scans/{id}/import`, job `scrape_import`, one request per Save. Each item names the district column, the state (or state column) and the year (or year column); a long table (one row per district per indicator, e.g. NFHS) also names its `indicator_column`, so each value is filed under its indicator and Clean folds it to one row per district. Each ticked table becomes a **Website table**: a `web_tables` row plus its values in `web_raw` (one value per row, exactly as found; a state or year picked for the whole table is also written on every row's `state_text` / `year_text`), and a `datasets` record card (`table_name` `web_raw`). Re-saving the same survey + page + place on the page + year replaces that year; another year is added beside it. Then the staging folder and the unticked findings are deleted.
- **Website warehouse (`modules/web_warehouse/`):** connector `web` in `/warehouse/{connector}` (`table` param = one Website table). Clean (`web_raw` → `web_clean`) rebuilds the table, runs the Clean pop-up's operations, parses numbers and matches districts scoped to the state; master keeps matched rows with a year. `GET /warehouse/web/tables` lists them with `mergeable` / `reason`. Spec: `docs/superpowers/specs/2026-11-05-website-warehouse-design.md`.
- **Ids:** every Website-flow table (`scrape_*`, `web_*`) uses `models/web_base.WebTableBase`: BIGINT `id`, UUID `external_id`, `created_at`, `updated_at`. Only `external_id` (`row.key`) leaves the database: URLs, job payloads, staging folder names.
- **Expiry and restarts:** unsaved scans expire after 24h. Startup reaps interrupted scans and purges expired ones.
- **Network rules:**
  - Every request the scraper makes itself goes through `scraping/fetcher.Fetcher`.
  - Every request the browser makes goes through `browser_proxy.FilteringProxy`, a localhost proxy that applies the same address guard (Chromium is launched with `--proxy-bypass-list=<-loopback>` so even localhost goes through it). One browser at a time.
  - The address guard in `safety.py` pins DNS and refuses private, loopback and metadata addresses.
  - robots.txt is ignored by default (user's decision, 2026-11-12); `PLATFORM_SCRAPE_OBEY_ROBOTS=true` turns obeying it back on. Requests are paced to 1 per second per host either way.
  - Certificates are verified with the operating system's checker (`truststore`) plus certifi's roots, like browsers and curl, so a valid site that also sends an old chain (www.nfhsiips.in) still opens. A real certificate fault is reported as `certificate_error`.
  - Getting past blocks (user's decision, 2026-11-12: read almost any URL an admin gives): requests look like a normal desktop Chrome (`scrape_user_agent`, browser-like Accept headers, also used by the headless browser); a page refused by a firewall/challenge or any 4xx/5xx except 404/410, or a CAPTCHA/login page with no data, is retried once in the browser even in `auto` mode (`never` is respected); a 429/503 is retried once after its `Retry-After` (capped at 30 s, at most twice per host per Search); file downloads send the page as `Referer` (full address to the same site, origin only to others, nothing https→http); a report-filter form (GET, drop-downs, nothing to type, no password/upload/CAPTCHA) on a page with no data is submitted once with its default choices; the browser retry only counts as through when it reaches tables, feeds or downloads; Census/HMIS/data.gov.in addresses are no longer refused. Limits raised: 600 s per Search, 100 files, 100 MB per file, 500 MB per Search, 120 s in the browser.
  - Still reported, not defeated: CAPTCHA solving, logins, IP rotation, unverifiable certificates.
- **Browser setup:** `pip install -r requirements.txt` brings Playwright; the server also needs Chromium: `.venv/bin/python -m playwright install --with-deps chromium` (about 300–400 MB of disk, 0.5–1 GB of memory while a browser Search runs). Without it, Searches still work and report `browser_unavailable`. Set `PLATFORM_SCRAPE_BROWSER_SANDBOX=false` only where Chromium's sandbox can't start (e.g. running as root in Docker); `PLATFORM_SCRAPE_BROWSER_ENABLED=false` turns browser mode off. Browser tests are marked `browser` and skip when Chromium can't launch.
- **Merge and Dashboard:** `POST /datasets/merge` with `web_tables` (`merging/web_join.py`) joins HMIS and Website rows on district + year (shared `year` column) and Census on district. Website columns are `web_<table name>_<indicator>`; `kpi/aggregation.py` counts them once per district per year, and `/kpi/aggregate` adds their source itself. Merge refuses past 1,400 `dashboard_master` columns. The 28 fixed cards stay Census + HMIS. Base spec: `docs/superpowers/specs/2026-11-03-website-tab-design.md`.

### Live dashboard sources (`modules/live_feeds/`)
Public dashboards (ABDM, NHA PM-JAY) whose charts are filled from JSON feeds. Spec: `docs/superpowers/specs/2026-11-25-live-dashboard-sources-design.md`.
- **Search** (browser) records each feed's request (method, body, safe headers: content-type/accept/origin/referer; `authorization` masked; `x-*` values never stored) and every xhr call in memory. `live_feeds.discover.describe` learns a `FeedTemplate` (incl. an anonymous token step: the token is found in an earlier reply, `where="whole"` or a JSON path), detects place level/figures/kinds (`detect.py`, 80% rules), and verifies a state→district drill-down by replaying with `state_code=10` (Bihar). Result in `finding.signals["live"]`; the API strips the template (`scraping.service.public_signals`).
- **Names:** `live_feeds/labels.py` reads the rendered page: a count figure whose place total is within 2% of a number on the page ("Overall 98,97,53,978") takes that card's title (`how: page`); figures still unnamed get the assistant's pick among the page's chart titles and their column labels, by index only (`naming.guess`, `how: assistant`, marked as a guess; off with `PLATFORM_SCRAPE_SUGGEST_NAMES=false`; no key = no guesses). Result in `live.labels` and `live.suggested_name`, used as Save defaults. A feed whose figures are all distinct small whole numbers (the site's state drop-down) gets `live.code_list` and is suggested skip.
- **Rename:** `PATCH /warehouse/web/tables/{id}` (table name; for feeds also figure names and kinds). Figure names are stored on every snapshot row, so raw/clean/master are renamed in the same commit; dashboard columns change at the next merge. A browser re-scan keeps the table's current names (`web_refresh.rescan_item`).
- **Save** of a feed needs no pickers: a `web_tables` row with `kind="feed"`, `template`, `indicator_meta` ({field: name, kind}); each Save/refresh appends a dated snapshot to `web_raw` (`level` state|district, `as_of`, year = financial year of `as_of`). Feed identity: `scraping.feeds.locator_matches` (address minus cache-busters, path, method, body minus timestamps/request ids; headers ignored).
- **Warehouse:** feed clean is incremental; master keeps the latest snapshot per place (`place_key` `s:<state_id>` / `d:<unique_id>`), financial year and indicator.
- **Merge:** district rows → `dashboard_master` website columns; state rows → `dashboard_state` (dynamic, one row per state per year; the sources' own state figures, never summed from districts). Only state-level sources: district merge skipped, `run_merge` returns `(None, summary)`. `GET /warehouse/web/state-values`; `/kpi/aggregate` adds a `state_values` block (counts get an India "sum of states"; rates never summed).
- **Auto refresh:** feed tables replay over HTTP via `Fetcher.send` (same guard and pacing); a failing state keeps its last value (warning); two direct failures switch the table to the browser re-scan (district figures then frozen, run `needs_review`). Each website link counts as its own source.

### Workflows (`modules/workflows/`)
Scheduled flows that run by themselves. Spec: `docs/superpowers/specs/2026-11-23-etl-agent-design.md`.
- **Engine vs types:** the engine (`workflows/*.py`) stores workflows, runs and per-step records, schedules them, keeps KPI history (`metric_snapshots`), compares runs, builds PDFs and writes notifications. It must not import from `workflows/etl/` or name ETL concepts. A type registers a config model plus its steps (`registry.register`). `etl_refresh` (`workflows/etl/`) is the first type: fetch → clean/master → merge → KPIs → checks → report → notify. Monitoring is meant to register as another type.
- **Runs** use their own `ThreadPoolExecutor(max_workers=1)` in `runner.py`, never the jobs pool. A manual run while one is going is a 409; a scheduled one is recorded `skipped`. Startup marks cut-off runs `interrupted` (`lifecycle.start`), and skips the engine with a warning if its tables are missing (migration not applied yet).
- **Scheduler:** a daemon thread ticks every `PLATFORM_WORKFLOW_TICK_SECONDS` (60). It claims a due workflow with a conditional UPDATE on `next_run_at` and computes the next slot from now, so downtime gives one catch-up run. Times are IST (`PLATFORM_WORKFLOW_TIMEZONE`). Default slots are spread over 01:00–05:00. `PLATFORM_WORKFLOW_SCHEDULER_ENABLED=false` turns it off; tests do.
- **Refresh safety:**
  - HMIS sources re-pull the last N years per year folder, and a year's old rows are deleted only after its new pull succeeded (`etl/hmis_refresh.py`).
  - A source that failed this run is not rebuilt, so its last good master stays.
  - The merge runs only when every rebuild succeeded.
  - `once` sources (Census) are fetched once.
- **Sources keep up with the survey** (`workflows/etl/sources.py`): every run first adds what the survey fetched or saved since that the refresh doesn't cover (same draft as adopt, `adopt.history_sources`), with the usual policy; a new table on a page the refresh already reads joins that page's source. The report and notification say "Added to the refresh: …". `DELETE /workflows/{id}/sources/{key}` removes one and records it in `config.removed_sources` so runs don't re-add it; `GET …/sources/available` + `POST …/sources` list and add now (the Auto refresh screen's "New in this survey").
- **Snapshots** are stored per period (`report_year_hmis` + `period_hmis` after a merge) and never summed across periods. India and state rows are kept for every period. District rows are kept only for the latest `district_periods`. Website values are kept per district and year only.
- **Partners:** every workflow and agent table carries a required `partner_id` (the partners table lives outside this backend). Nimbli has its own row there and is the default: no partner given (request, job, internal caller) means `PLATFORM_DEFAULT_PARTNER_ID` (`app/core/partner.py`), and `scope.partner_filter(col, None)` matches Nimbli's rows. Only `agent_documents` keeps NULL, meaning shared by every partner. **Not exposed for now** (user, 2026-11-29: white-label comes later): no endpoint takes `partner_id`; `/workflows`, `/notifications` and `/agent` routers use `PARTNER = None` (Nimbli), and responses don't return it. White-label later = take the partner from the caller's login there. The older tables (scans, Website tables, datasets, Census/HMIS layers, jobs) have no `partner_id` at all, and no endpoint checks who the caller is (no auth).
- Reports go to `PLATFORM_REPORTS_DIR` (default `data/exports/reports/`), named `workflow_<id>_run_<id>.pdf`.

### Agent (`modules/agent/`, `app/llm/`)
Nima, the Nimbli assistant (the name is in `graph.BASE_RULES` and the 503 text): a chat that answers from stored data and proposes changes. Spec §9 and §12; plan `docs/superpowers/plans/2026-11-23-agent-core-etl-capability.md`.
- **Model:** gpt-oss-120b on AWS Bedrock Mantle, Mumbai (`app/llm/client.py`, through the `openai` SDK with its own retries off; our single retry fits the turn's time budget). Settings: `PLATFORM_LLM_BASE_URL`, `PLATFORM_LLM_MODEL`, `PLATFORM_LLM_API_KEY` (or `AWS_BEARER_TOKEN_BEDROCK`), `PLATFORM_LLM_TIMEOUT_SECONDS`, `PLATFORM_LLM_REPORT_SUMMARY`. **Never send `response_format`** (it returned broken JSON there); `jsonreply.json_reply` asks for JSON in the prompt and validates with Pydantic. Every call is logged to `llm_calls` (purpose, tokens, latency; never the prompt).
- **Turn = LangGraph graph** (`agent/graph.py`, design `docs/superpowers/specs/2026-11-30-agent-langgraph-design.md`): `start_turn` (conversation, redaction, routing, system prompt) → `tool_agent` sub-graph (`call_model` → `run_tools` | `nudge` | `check_answer` → `finish`; `run_tools` → `ask_user` ends the turn). State is plain data; the DB session, scope and client go in the runtime context (`TurnContext`). No checkpointer yet (slot in `build_graph`): add one when a flow must pause across messages. A new flow (survey creation, monitoring) = another sub-graph node after `start_turn`. `loop.handle_message` is the entry point; helpers live in `agent/tooling.py` and `agent/answers.py`. No LangChain chat models.
- **Chat history:** `GET /agent/conversations?user_id=&survey_id=` lists the user's chats with a message, newest activity first (title = first question, 80 chars; `append` bumps `updated_at`). The front end resumes a chat by sending its `conversation_id` to `POST /agent/chat`; an unknown id, or one belonging to another user/survey/partner, starts a fresh chat and the reply carries the new id (`conversations.get_or_create`). Reading a chat (`GET /agent/conversations/{id}`) still 404s for those (`get_owned`). The front end must send the chat's own `survey_id` with both calls.
- **Numbers:** the model never produces a number anyone relies on. `llm/guard.py` checks every number in a reply against the tool results / facts it was given. A chat reply that fails is regenerated once, then replaced by the tool result as a table. A report summary that fails is dropped, and the code-built summary stays.
- **Scope:** `AgentScope` (partner, user, survey) comes from the request, never from the model. Tool handlers receive it; scope keys in model arguments are stripped.
- **Core vs capabilities:** core modules (`agent/*.py`, `agent/rag/`, `app/llm/`) must not import from `agent/capabilities/` or name ETL concepts. A capability (`capabilities/etl/`) brings `read` tools, `propose` tools and action handlers, and registers in `capabilities/__init__.py`. A `propose` tool only creates a pending `AgentAction`; the change happens in its handler when a person approves (`POST /agent/actions/{id}/approve`). Handlers check `based_on` (the workflow version) and refuse a stale proposal with 409. To add survey creation or monitoring, add a capability folder and register it; routing between capabilities turns on by itself once there are two.
- **Search (RAG):** `agent_documents`, with collections `indicators`, `sources` (shared), and `runs` and `columns` (per survey, indexed after every workflow run by a runner listener). Keyword search works everywhere. pgvector search is used when the DB is Postgres with the `vector` extension and `pip install -r requirements-rag.txt` (sentence-transformers, `PLATFORM_EMBEDDING_MODEL`) is done. Re-index the shared collections with `POST /agent/index`.
- **Tests never call the real model:** `tests/conftest.py` blanks the key, and tests inject `FakeLlm` via `llm.client.set_client`. `scripts/run_agent_eval.py --survey <id>` runs `tests/agent_eval/questions.yaml` against the real model and DB (costs money; needs the migrations applied).

### Exports
CSV exports are split by acquisition method into `data/exports/{api,web,file,merged}/`, with filenames `<method>__<connector>__<name>__<id>.csv` (`reports/naming.py`). They are written as UTF-8 with BOM so Excel shows Indian place names correctly.

## Stale parts of `platform/README.md`
- Paths `backend/app/sources.py` and `backend/app/semantic.py` now live at `app/modules/sources/` and `app/modules/merging/semantic.py`.
- Several listed endpoints no longer exist: `/datasets/{id}/profile`, `/datasets/{id}/clean`, `/datasets/merge/suggest`, `/datasets/{id}/aggregate`, `/datasets/{id}/export/csv|excel`.
- The README doesn't cover the newer surfaces: `/warehouse/{connector}`, `/ingest/fetch`, `/ai-data`, and `/kpi/{catalog,compute,dashboard,aggregate,dimensions,generate}`.

Check the routers (or `/docs`) for the current API.
