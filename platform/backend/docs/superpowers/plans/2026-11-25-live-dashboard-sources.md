# Live Dashboard Sources Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A functional user pastes a dashboard link (ABDM, NHA PM-JAY), ticks its data feeds and gets them on the dashboard and on the Auto refresh schedule — at district level where the feed drills down, state level otherwise — with no column/code/JSON choices in the normal case.

**Architecture:** Feeds already captured by the browser scan now also keep their request (method, body, safe headers) and any anonymous token step. A new `app/modules/live_feeds/` package learns a replayable template per feed, verifies a state drill-down by replaying it for Bihar, detects place level / indicators / kinds, and writes dated snapshots into the existing website warehouse (`web_*`, extended with `level`, `as_of`, `place_key`). District rows merge into `dashboard_master` as website columns today; state rows go to a new dynamic `dashboard_state` table and the KPI aggregate. Auto refresh replays templates over plain HTTP; on repeated failure it falls back to the existing browser re-scan.

**Tech Stack:** FastAPI, SQLAlchemy 2, Alembic (hand-written migration), pandas, requests (via `scraping.fetcher.Fetcher`), Playwright (existing), pytest.

**Spec:** `docs/superpowers/specs/2026-11-25-live-dashboard-sources-design.md`

## Global Constraints

- Every request the replay makes goes through `Fetcher` (address guard, 1 req/s/host pacing, desktop-Chrome UA). Never `requests` directly.
- Never store cookies; never store a token value; header allow-list for templates: `content-type`, `accept`, `origin`, `referer`, `x-*` (not `x-amz-*`/`x-forwarded-*`). `authorization` is recorded only as "needs token" + prefix.
- Token step only for anonymous calls (no user-typed input); templates never returned by any API response.
- Only `count` indicators are ever summed; `rate`/`unknown` shown per place only.
- A state figure is always the source's own; never sum districts into a state figure for storage.
- Tests never touch the network: fixtures under `tests/live_feeds/fixtures/` (from the 2026-11-25 spike, token masked) and fake fetchers.
- Migrations generated/hand-written only; never applied (user applies `venv/bin/alembic upgrade head`).
- Detection thresholds: 80% (place match, numeric fields, drill verification).

## Review Focus

1. A feed whose reply ignores `state_code` (NHA `hospAddmission/trend`) must not be marked drill-down — the Bihar verification decides.
2. Two ABDM feeds with the same URL but different bodies (`type: HITS` vs others) must stay distinct tables/templates.
3. A refresh where some states fail: earlier snapshot kept for those states, warning lists how many.
4. Static website tables (non-feed) behave exactly as before — clean, master, merge, refresh.
5. Token expiry mid-loop: one fresh token fetch and retry per refresh, then fail the state.

---

### Task 1: `Fetcher.send` — any method, JSON/text body, headers

**Files:** Modify `app/modules/scraping/fetcher.py`; Test `tests/live_feeds/test_fetcher_send.py`

**Interfaces — Produces:** `Fetcher.send(method: str, url: str, *, body: str | None, headers: dict[str, str], max_bytes: int) -> Fetched` (same guard, pacing, deadline, 429/503 handling and size cap as `get`; robots not checked for feeds, as with `get(check_robots=False)`).

- [ ] Tests: `test_send_posts_body_and_headers` (local http server echo: method POST, body, a custom header arrive); `test_send_refuses_private_address` (ScrapeBlocked private_address with default policy); `test_send_caps_size`.
- [ ] Run, watch fail; implement by generalising `_send` (method/body/headers params) and reusing `_read`; run green; commit `feat(scrape): Fetcher.send for replaying data feeds`.

### Task 2: Record feed requests; learn templates and token steps

**Files:** Modify `app/modules/scraping/discover_browser.py` (`Feed`, `_read_feeds`, responses list keeps request), `app/modules/scraping/feeds.py` (locator gets `request`); Create `app/modules/live_feeds/__init__.py`, `app/modules/live_feeds/template.py`; Fixtures `tests/live_feeds/fixtures/{abdm,nha}_feeds.json`; Test `tests/live_feeds/test_template.py`

**Interfaces — Produces:**
- `Feed` gains `request_body: str | None = None`, `request_headers: dict = {}` (allow-listed; `authorization` value replaced by `"<token>"` keeping its prefix, e.g. `"Bearer <token>"`), and `prior: list[Feed]`-free design: token detection works on the scan's list of recorded responses incl. non-JSON replies of xhr/fetch POSTs (keep the first 4 KB of text replies as `text_head` for token matching only, never stored in findings).
- Locator for feed tables: `{"source": "feed", "feed_url", "path", "pages", "request": {"method", "body", "headers"}}` — `body` included, so same-URL feeds differ.
- `live_feeds.template.FeedTemplate` (pydantic): `url, method, body: str | None, headers: dict, path: str, token: TokenStep | None, state_param: StateParam | None, replay: Literal["http","browser"] = "http"`.
- `TokenStep`: `url, method, body: str | None, headers: dict, where: Literal["whole"] | str (JSON path like "$.data.token"), header: str, prefix: str`.
- `StateParam`: `where: Literal["body","query"], key: str, values: list[tuple[str, str]]` (code, state name).
- `learn(feed_locator: dict, recorded: list[RecordedCall]) -> FeedTemplate` where `RecordedCall(url, method, body, headers, reply_text_head, real_auth: str | None)` — the real auth value exists only in memory during the scan to find which earlier reply contains it, then is dropped.
- `state_key(body: str | None, url: str) -> tuple[str, str] | None` — first key matching `state_code|statecode|state_id|stateid|st_code|state` (case-insensitive) in JSON body or query.

- [ ] Tests (fixtures from spike): `test_locator_keeps_request_and_distinguishes_bodies`; `test_token_found_as_whole_reply` (NHA: awsidam reply is the bare JWT → `where="whole"`, header `authorization`, prefix `Bearer `); `test_token_found_in_json_path`; `test_no_token_when_feed_has_no_auth` (ABDM); `test_state_key_from_body` (`state_code`); `test_template_never_contains_token_value`.
- [ ] Fail → implement → green → commit `feat(live-feeds): record feed requests, learn replay templates and token steps`.

### Task 3: Replay and drill-down verification

**Files:** Create `app/modules/live_feeds/replay.py`; Test `tests/live_feeds/test_replay.py`

**Interfaces — Produces:**
- `fetch(template: FeedTemplate, fetcher: Fetcher, *, state_code: str | None = None, token: str | None = None) -> tuple[object, str | None]` → (parsed JSON payload, token used). Gets a token via `template.token` when needed; on 401/403/500 with a token, refreshes the token once and retries.
- `fetch_all(template, fetcher) -> FetchAll(default: object | None, by_state: dict[str, object], failed: list[str])` — default view, then each `state_param.values` code when drill-down.
- `verify_drill(template, fetcher, records_path: str) -> StateParam | None` — replay for code `"10"`; drill-down iff ≥ 80% of the reply's place texts match Bihar districts (`detect.match_districts`). Values = Census codes 1..35 from the district master (names from it).

- [ ] Tests with a fake fetcher returning fixture replies: `test_fetch_gets_token_then_feed` (token header sent as `Bearer <tok>`); `test_fetch_refreshes_token_once_on_401`; `test_verify_drill_true_for_district_reply` (NHA `trend` Bihar fixture); `test_verify_drill_false_when_code_ignored` (hospAddmission same 36 states); `test_verify_drill_false_for_single_row` (hospEmpanell Meghalaya); `test_fetch_all_records_failed_states`.
- [ ] Fail → implement → green → commit `feat(live-feeds): replay feeds with token step; verify state drill-down`.

### Task 4: Detection — place field, level, indicators, kind

**Files:** Create `app/modules/live_feeds/detect.py`; Test `tests/live_feeds/test_detect.py`

**Interfaces — Produces:**
- `match_states(texts) -> dict[str, tuple[int, str]]` (text → (state_id, canonical)) using `state_aliases` + crosswalk names; `match_districts(texts, state_id) -> dict[str, int]` (text → unique_id) scoped to the state.
- `read_rows(payload, path: str, *, state_id: int | None) -> FeedRows` with `FeedRows(place_field, level: "state"|"district"|None, indicators: dict[str, str]  # field -> kind, rows: list[dict]  # {place_text, state_id, unique_id|None, values{field: float|None}}, dropped: list[str])`.
- `kind_of(field: str, values: list[float]) -> "count"|"rate"|"unknown"` per spec §7.

- [ ] Tests: `test_state_level_abdm` (36 states, `value` count, `hfrTotal` empty ignored); `test_district_level_bihar_drops_not_yet_updated`; `test_rate_by_name_and_by_range`; `test_unknown_when_mixed`; `test_no_level_when_places_unmatched`.
- [ ] Fail → implement → green → commit `feat(live-feeds): detect place level, indicators and kinds`.

### Task 5: Scan integration — templates and detection on feed findings

**Files:** Modify `app/modules/scraping/scan.py` (`add_feeds`), `app/modules/scraping/discover_browser.py` (hand recorded calls to the scan); Test `tests/live_feeds/test_scan_feeds.py`

**Interfaces — Produces:** each feed finding's `signals["live"] = {"template": FeedTemplate-json, "level", "place_field", "indicators": {field: kind}, "drill": bool, "rows": int, "dropped": [..], "summary": "<plain line>"}`. Verification replays happen inside the scan job, only for feeds whose default reply is state-level, through the scan's `Fetcher`, within its deadline; a failed verification leaves `drill: false` and `replay: "browser"` if even the default replay fails.

- [ ] Tests (monkeypatched render returning fixture feeds + fake fetcher): `test_feed_finding_gets_live_signals`; `test_drill_marked_only_when_verified`; `test_signals_contain_no_token`; `test_plain_tables_unchanged`.
- [ ] Fail → implement → green → commit `feat(scrape): feed findings carry replay template and detection`.

### Task 6: Storage — models and migration

**Files:** Modify `app/models/web_warehouse.py`; Create `alembic/versions/<rev>_live_feed_columns.py` (hand-written; down_revision = `b5d81f0c6e2a`); Test `tests/live_feeds/test_models.py`

**Interfaces — Produces:**
- `WebTable`: `kind: str = "table"` (`table|feed`), `template: dict | None`, `level: str | None`, `indicator_meta: dict | None` (`{field: {"name", "kind"}}`).
- `WebRaw`, `WebClean`, `WebMaster`: `level: str = "district"`, `as_of: datetime | None`.
- `WebMaster`: `unique_id` nullable; `place_key: str` NOT NULL (`"d:<unique_id>"` / `"s:<state_id>"`); unique `(web_table_id, place_key, year, indicator)` replaces `uq_web_master_key`. Migration backfills `place_key = 'd:' || unique_id`.

- [ ] Tests: `test_feed_table_round_trip`; `test_master_place_key_unique`. Verify migration with the in-memory compare script (as for the agent migrations: upgrade on SQLite, `compare_metadata` → no diffs for `web_*`).
- [ ] Fail → implement → green → commit `feat(web-warehouse): feed tables, levels and snapshots columns`.

### Task 7: Save feed findings and write snapshots

**Files:** Modify `app/modules/scraping/importer.py`, `app/modules/scraping/schemas.py` (`ImportItem.indicators: dict[str, {name, kind}] | None`); Create `app/modules/live_feeds/snapshot.py`; Test `tests/live_feeds/test_save_feed.py`

**Interfaces — Produces:**
- `snapshot.write(db, table: WebTable, fetched: FetchAll, as_of: datetime) -> SnapshotResult(rows, states_ok, states_failed, dropped)` — appends `web_raw` rows (one per place × indicator) with `level`, `as_of`, `place_text`, `state_text`, `year_text = financial year of as_of`, `column_name = indicator name`.
- Importer: a feed finding with `signals.live.level` needs no place/state/year; `_check_item` skips those checks for it; `_save_one` creates/updates the `WebTable(kind="feed", template, level, indicator_meta)` (keyed by survey + locator, no year), replays `fetch_all` (job context; Fetcher with the scan deadline setting) and calls `snapshot.write`. Feed finding without `signals.live.level` falls back to today's pickers (validation as now).

- [ ] Tests (fake fetcher): `test_save_feed_without_pickers`; `test_save_feed_district_loop_writes_both_levels` (default view → state rows, loop → district rows); `test_indicator_rename_and_kind_kept`; `test_save_again_appends_snapshot_not_replaces`; `test_unconfident_feed_still_needs_year`.
- [ ] Fail → implement → green → commit `feat(live-feeds): save feeds with no column choices; dated snapshots`.

### Task 8: Clean and master for feed tables

**Files:** Modify `app/modules/web_warehouse/service.py`; Test `tests/live_feeds/test_feed_warehouse.py`

**Interfaces — Produces:** for `kind="feed"` tables `_clean_table` matches by level (state rows → `state_id`; district rows → crosswalk within state), keeps `as_of`, `level`; `_master_rows` keeps, per (place_key, financial year, indicator), the **latest `as_of`** within that year; `list_tables` adds `level`, `kind`, `latest_as_of`; a state-level feed's `reason` is `None` with `mergeable: true` and `"merge": "state"`.

- [ ] Tests: `test_feed_clean_state_and_district_levels`; `test_master_latest_snapshot_per_year`; `test_static_tables_unchanged` (an existing static-table test path still yields the same master).
- [ ] Fail → implement → green → commit `feat(web-warehouse): clean/master for live feed tables`.

### Task 9: Merge — district columns, `dashboard_state`, state values endpoint

**Files:** Modify `app/modules/merging/web_join.py`, `app/modules/merging/run.py`; Create `app/modules/live_feeds/state_dashboard.py`; Modify `app/modules/web_warehouse/router or warehouse router` to add `GET /warehouse/web/state-values`; Test `tests/live_feeds/test_merge_feeds.py`

**Interfaces — Produces:**
- `load_web_frames` reads district-level master rows only (state rows excluded).
- `state_dashboard.build(db, survey_id) -> int` — (re)creates the survey's rows in `dashboard_state` (dynamic table like `dashboard_master`; columns `survey_id, state_id, state_name, year, web_<table>_<indicator>...`), from state-level master rows.
- `run_merge`: a survey whose ticked website tables are all state-level, or that has < 2 district-level sources, builds `dashboard_state` and records "district merge skipped" instead of failing; otherwise merges as before **and** builds `dashboard_state`.
- `GET /warehouse/web/state-values?survey_id&indicator&history=false` → latest (or all snapshots) per state, with `kind`, `as_of`.

- [ ] Tests: `test_district_feed_columns_in_dashboard_master`; `test_state_feed_never_in_dashboard_master`; `test_dashboard_state_rows`; `test_state_only_survey_skips_district_merge`; `test_state_values_endpoint_latest_and_history`.
- [ ] Fail → implement → green → commit `feat(merge): live feeds — district columns, dashboard_state, state values`.

### Task 10: KPI aggregate at state level

**Files:** Modify `app/modules/kpi/service.py`; Test `tests/live_feeds/test_kpi_state.py`

**Interfaces — Produces:** `aggregate_for_survey` with a state-level grouping uses `dashboard_state` for columns that exist only there (source's own state figures); India total for such a column = sum of states for `count` kind only, else `unavailable`; at district level they are `unavailable` with a note.

- [ ] Tests: `test_state_column_grouped_by_state`; `test_state_rate_has_no_india_total`; `test_state_column_unavailable_at_district`.
- [ ] Fail → implement → green → commit `feat(kpi): state-level live values in aggregate`.

### Task 11: Auto refresh — replay feeds, warnings, fallback; config counting

**Files:** Modify `app/modules/workflows/etl/web_refresh.py`, `app/modules/workflows/etl/config.py` (two-source counting), `app/modules/workflows/etl/validate.py`, `app/modules/workflows/etl/adopt.py` (feed tables → `refresh: every_run`), `app/modules/workflows/etl/steps.py` (merge step: build `dashboard_state`, skip district merge when allowed); Test `tests/live_feeds/test_refresh_feeds.py`

**Interfaces — Produces:** for a `WebSource` whose tables are feed tables, `refresh_web_source` replays each table's template (`fetch_all`) and writes a snapshot; failed states → warning "N of M states not refreshed"; all failed → source failed; `replay: http` failing on two consecutive runs (tracked in `source_state[key]["http_failures"]`) switches to the existing browser re-scan path (finding feeds again by locator incl. body) and says so. `EtlConfig._check` counts each web source as its own source; a setup is valid when ≥ 2 sources in total.

- [ ] Tests: `test_refresh_feed_source_appends_snapshot`; `test_partial_states_warning`; `test_fallback_to_browser_after_two_http_failures`; `test_two_web_sources_are_a_valid_setup`; `test_adopt_feed_tables_every_run`; `test_state_only_setup_run_builds_dashboard_state`.
- [ ] Fail → implement → green → commit `feat(workflows): refresh live feed sources by replay with browser fallback`.

### Task 12: Test UI — feed findings, plain Save preview, levels

**Files:** Modify `app/static/ui/app.js`, `app/static/ui/style.css`; Test `tests/test_local_ui.py`

- Search results: feed findings show `signals.live.summary` ("ABHA accounts — 36 states · goes to district level · as of each refresh").
- Save form: a feed finding with `signals.live.level` shows the summary, one row per indicator (tick, name box, kind select), dropped places; no district/state/year pickers. Without `level`: today's pickers.
- Fetched Data / Website tables: show `level` and `latest_as_of`; a "State values" view calling `/warehouse/web/state-values`.

- [ ] Test: `test_ui_has_live_feed_save_preview` (strings in app.js: `signals.live`, `state-values`). Manual browser check against fixtures-backed throwaway DB.
- [ ] Commit `feat(ui): live feed preview and state values in the test portal`.
