# File uploads, part 3 (test portal and portal guide) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The local test portal runs the whole upload flow, and the Laravel team has a guide section with every call they need.

**Architecture:** The test portal (`app/static/ui/app.js`, plain JS, committed on `test_main` only) replaces its "Upload file" option (today `POST /ingest/upload`) with the new flow and reuses its Website review and Save screens; its Merge screen lists uploaded tables. `docs/frontend-guide.md` gets an "Uploads" section; `docs/dashboard-frontend-guide.md` notes the new figure group.

**Tech Stack:** plain JavaScript (existing test portal), Markdown.

**Spec:** `docs/superpowers/specs/2026-12-14-file-uploads-design.md` §13. Requires parts 1 and 2.

## Global Constraints

- The test portal is committed on `test_main` only, in its **own** commit (`chore(ui): …`), never cherry-picked to deployment branches; the guide commit is separate.
- Label: "CSV, Excel, JSON, PDF, Word or ZIP · up to 20 files · 50 MB each".
- The browser sends files straight to the `url` + `fields` our API returns (S3 or, without a bucket, our local route); it never sends a file to any other route.
- Existing test portal checks (`tests/test_local_ui.py`) keep passing.

## Review Focus

1. **One of several files fails to upload in the browser**: the portal offers to skip it (`start` with `skip`) rather than leaving the batch stuck. Check added in Task 1.
2. **The bucket's CORS refuses the browser's POST**: the portal shows the error with "check the bucket's CORS rule", not a silent hang. Check added in Task 1.
3. **A batch that is still reading when its review screen opens**: the screen polls the job like a Website search does. Check added in Task 1.
4. **The guide's example answers match the real API** (field names): the guide's JSON examples are taken from real responses in a test run. Check added in Task 2.
5. **The Merge screen with both Website and uploaded tables**: both lists send their ids in the right request fields. Check added in Task 1.

---

### Task 1: Test portal upload flow

**Files:**
- Modify: `app/static/ui/app.js`, `app/static/ui/index.html` (if a template needs it), `app/static/ui/style.css` (only if needed)
- Test: `tests/test_local_ui.py`

**Interfaces:**
- Consumes: `POST /uploads`, `POST /uploads/{id}/start`, `GET /uploads/{id}`, `GET /uploads/{id}/findings/{fid}/rows`, `POST /uploads/{id}/import`, `GET /jobs/{id}`, `GET /warehouse/upload/tables`, `POST /warehouse/upload/clean|master`, `POST /datasets/merge` (`upload_tables`).
- Produces: in the Fetch Data screen, "Upload files" (multiple file picker, the label above) → links → one `fetch(url, {method: "POST", body: FormData(fields + file)})` per file in parallel → on any failure a list with "Skip and continue" (start with `skip`) and, for a network/CORS error, "check the bucket's CORS rule" → start → poll the job → the Website review screen fed from `GET /uploads/{id}` (tables grouped by file, each file's status and "open original" link) → Save via `/uploads/{id}/import`. The Merge screen gets an "Uploaded tables" list (tick boxes from `/warehouse/upload/tables`, `mergeable` / `reason`) sending `upload_tables`.

- [ ] **Step 1: Add checks to `tests/test_local_ui.py`** (same string-level style as the file's existing tests):

```python
def test_upload_flow_calls_new_routes():   # app.js has "/uploads", "/start", "/import", "upload_tables",
                                           # "/warehouse/upload/tables"; no "/ingest/upload"
def test_upload_label():                   # "CSV, Excel, JSON, PDF, Word or ZIP · up to 20 files · 50 MB each"
def test_failed_file_can_be_skipped():     # Review Focus 1: "Skip and continue" and a start body with "skip"
def test_cors_hint():                      # Review Focus 2: "check the bucket's CORS rule"
def test_review_polls_job():               # Review Focus 3: the upload review uses the same job polling helper as Search
def test_merge_sends_both_lists():         # Review Focus 5: merge body has web_tables and upload_tables
```

- [ ] **Step 2: Run them to make sure they fail.** Run: `venv/bin/python -m pytest tests/test_local_ui.py -q -p no:warnings`. Expected: the new checks FAIL.
- [ ] **Step 3: Change `app.js`.** Then run the server locally without a bucket and walk the flow by hand once (two files, one broken; Save; Clean; master; Merge with Census), noting what was seen.
- [ ] **Step 4: Run the checks.** Run: `venv/bin/python -m pytest tests/test_local_ui.py -q -p no:warnings`. Expected: all pass.
- [ ] **Step 5: Commit (test portal only, own commit).**

```bash
git add app/static/ui/ tests/test_local_ui.py
git commit -m "chore(ui): test portal uploads files straight to storage and merges uploaded tables (test_main only)"
```

### Task 2: Portal guide

**Files:**
- Modify: `docs/frontend-guide.md` (new section "Uploads"), `docs/dashboard-frontend-guide.md` (figure group "Uploaded file", `meta.sources`)
- Test: `tests/uploads/test_guide_examples.py`

**Interfaces:**
- Produces: the guide section covers, in order: picking files and the label; `POST /uploads` (request, 201 answer, errors 413/415/422/429); sending each file to S3 with `fields` (a JavaScript snippet with `FormData`); the bucket's CORS rule (POST from the portal's site); `POST /uploads/{id}/start` (409 + `skip`); polling the job; `GET /uploads/{id}` and the review screen (tables grouped by file, open original); Save (`POST /uploads/{id}/import`, same item fields as Website Save); `/warehouse/upload/tables`, Clean, master; Merge (`upload_tables`); what changes on the Dashboard (group "Uploaded file", `upload_` names). Laravel routes to forward, one per line.

- [ ] **Step 1: Write the check** `test_guide_examples_match_api`: the guide's fenced JSON blocks under "Uploads" parse, and each top-level key of the `POST /uploads` and `GET /uploads/{id}` examples exists in a real response from a test run (Review Focus 4).
- [ ] **Step 2: Run it to make sure it fails.** Run: `venv/bin/python -m pytest tests/uploads/test_guide_examples.py -q -p no:warnings`. Expected: FAIL (no section yet).
- [ ] **Step 3: Write the guide sections.**
- [ ] **Step 4: Run it, then the full suite.** Run: `venv/bin/python -m pytest -q -p no:warnings`. Expected: all pass.
- [ ] **Step 5: Commit.**

```bash
git add docs/frontend-guide.md docs/dashboard-frontend-guide.md tests/uploads/test_guide_examples.py
git commit -m "docs(uploads): portal guide for uploads, review, Save and merge"
```
