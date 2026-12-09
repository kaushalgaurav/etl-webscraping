# Report design previews Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `GET /dashboard-report/designs` returns a picture of each design's cover and first inside page as signed S3 links, so the portal's template picker can show what the PDF will look like.

**Architecture:** A dev script prints a sample report per design through the real pipeline and saves page 1 and 2 as PNGs beside the design's art (committed). A new `previews.py` uploads each PNG to S3 once (name carries its content hash), signs 1-hour links, reuses them until 10 minutes before expiry, and falls back to a local backend route when no bucket is set. `storage.py` gains two S3 primitives.

**Tech Stack:** FastAPI, boto3 (moto in tests), Playwright Chromium (existing `printer.Printer`), pypdfium2 (already installed) + Pillow.

**Spec:** `docs/superpowers/specs/2026-12-09-report-design-previews-design.md`

## Global Constraints

- Response keeps `key`, `label`, `colours`; adds `previews: {cover, page}` (string or `null`) and `expires_at` (ISO string or `null`).
- S3 key: `<PLATFORM_REPORTS_S3_PREFIX>designs/<key>/<cover|page>-<first 8 hex of sha256>.png`, `ContentType image/png`, `CacheControl "public, max-age=31536000, immutable"`.
- New setting `reports_preview_link_seconds: int = 3600` (env `PLATFORM_REPORTS_PREVIEW_LINK_SECONDS`). PDFs keep `reports_link_seconds`.
- A link is reused until 600 s before it expires.
- Upload/sign failure → that preview `null` + log warning; the endpoint never 500s over a preview.
- No bucket → `previews` point at `GET /dashboard-report/designs/{key}/{which}.png` (`which` ∈ `cover`, `page`), `expires_at` `null`.
- Files: `templates/designs/<key>/preview-cover.png`, `preview-page.png`, ~600 px wide. English only.

## Review Focus

- Picture file not built yet for one design → that design's previews `null`, others fine (Task 2 test `test_missing_file_gives_null`).
- S3 down / bucket wrong → `null`, 200 response, no repeated slow retries on the same call beyond boto's 2 attempts (Task 2 test `test_upload_failure_gives_null`).
- Picture rebuilt while server runs → content hash changes the key; the remembered upload is keyed by hash so the new file uploads (Task 2 test `test_changed_file_gets_new_key`).
- Local route asked for `../tokens.css` or an unknown design → 404, never another file (Task 2 test `test_local_route_refuses_other_files`).
- Two `/designs` calls within the hour → same URLs (browser cache works) and only one upload (Task 2 test `test_second_call_reuses_upload_and_link`).

---

### Task 1: S3 primitives for previews

**Files:**
- Modify: `app/core/config.py` (after `reports_link_seconds`)
- Modify: `app/modules/dashboard_report/storage.py`
- Test: `tests/dashboard_report/test_storage.py`

**Interfaces:**
- Produces: `storage.put_object(key: str, data: bytes, content_type: str, cache_control: str | None = None) -> None` (raises `StorageError`); `storage.has_object(key: str) -> bool`; `storage.presign(key: str, seconds: int) -> str`.

- [ ] **Step 1: Tests** — `test_put_object_sets_type_and_cache` (moto: object has `ContentType == "image/png"`, `CacheControl` as given), `test_has_object` (False before, True after), `test_presign_plain_get` (URL contains the key and `X-Amz-Expires=3600`).
- [ ] **Step 2:** run `venv/bin/python -m pytest tests/dashboard_report/test_storage.py -q` → new tests fail.
- [ ] **Step 3:** implement; `put` reuses `put_object`; `has_object` = `head_object`, 404/NoSuchKey → False, other errors raise `StorageError`.
- [ ] **Step 4:** tests pass.

### Task 2: previews module, endpoint fields, local route

**Files:**
- Create: `app/modules/dashboard_report/previews.py`
- Modify: `app/modules/dashboard_report/designs.py` (`preview_path`), `app/modules/dashboard_report/router.py`
- Test: `tests/dashboard_report/test_previews.py`, `tests/dashboard_report/test_report_api.py::test_designs_endpoint`

**Interfaces:**
- Consumes: Task 1.
- Produces: `designs.PREVIEWS = ("cover", "page")`; `designs.preview_path(key: str, which: str) -> Path | None` (None for unknown key/which or missing file); `previews.links(local_url: Callable[[str, str], str]) -> dict[str, dict]` mapping design key → `{"previews": {"cover": str|None, "page": str|None}, "expires_at": str|None}`; `previews.reset()` clears the remembered uploads/links (tests).

- [ ] **Step 1: Tests** (moto bucket fixture like test_storage; PNG files written into a tmp designs folder via monkeypatching `designs.TEMPLATES_DIR`):
  - `test_s3_links_and_key_names`: keys `nimbli-reports/designs/blocks/cover-<sha8>.png` exist; `expires_at` ≈ now + 3600.
  - `test_second_call_reuses_upload_and_link`: same URLs; `put_object` called once per file.
  - `test_changed_file_gets_new_key`.
  - `test_missing_file_gives_null`.
  - `test_upload_failure_gives_null` (patch `storage.put_object` to raise `StorageError`).
  - `test_local_links_without_bucket`: previews are `local_url(key, which)`, `expires_at is None`.
  - API: `/dashboard-report/designs` items have `previews` and `expires_at`; `GET /dashboard-report/designs/blocks/cover.png` → 200 `image/png`; `/designs/blocks/tokens.png`, `/designs/nope/cover.png` → 404.
- [ ] **Step 2:** run → fail.
- [ ] **Step 3:** implement. Remembered state: module dicts behind a `threading.Lock`: `uploaded: set[str]` (S3 keys), `signed: dict[str, tuple[str, datetime]]`. Before uploading, `has_object` (so a restart doesn't re-upload). Router: `designs.public()` items merged with `previews.links(lambda k, w: str(request.url_for("design_preview", key=k, which=w)))`; route `design_preview` returns `FileResponse(media_type="image/png")` with `Cache-Control: public, max-age=3600`.
- [ ] **Step 4:** tests pass, plus `tests/dashboard_report -q`.

### Task 3: build the pictures

**Files:**
- Create: `scripts/build_design_previews.py`
- Create: `app/modules/dashboard_report/templates/designs/<key>/preview-cover.png`, `preview-page.png` (8 files)
- Test: `tests/dashboard_report/test_designs.py::test_preview_pictures_built`

- [ ] **Step 1: Test** — every design has both files; each opens with Pillow as PNG, width 560–640, height > width.
- [ ] **Step 2:** run → fail.
- [ ] **Step 3:** script: throwaway in-memory SQLite session; `dashboard.service.get_context` patched to `tests.dashboard.helpers.context()`; `view = service.view(db, 1, Filters(state="Bihar"), SECTIONS + ["insights"])`; one `Printer`; per design `render.html(view, design=key, survey_name="Sample survey", maps=render.maps_for(view))` → pdf → pypdfium2 pages 0 and 1 at scale giving 600 px width → PNG (Pillow `optimize=True`). Run: `venv/bin/python scripts/build_design_previews.py`.
- [ ] **Step 4:** test passes; look at the 8 images.

### Task 4: frontend guide and test portal

**Files:**
- Modify: `docs/dashboard-frontend-guide.md` (Design section), `app/static/ui/app.js` (design radio shows `previews.cover` thumbnail, swatches when null), `CLAUDE.md` (one line under Reports → Designs)

- [ ] **Step 1:** guide: new JSON example, "show `previews.cover` (click → `previews.page`); fetch `/designs` again after `expires_at`; `null` → swatches".
- [ ] **Step 2:** test portal thumbnail; `tests/test_local_ui.py` still passes.
- [ ] **Step 3:** full `venv/bin/python -m pytest tests/dashboard_report tests/test_local_ui.py -q` passes.
