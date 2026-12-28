# Frontend guide: Website data, Auto refresh and Nima (the assistant)

For the frontend developer building the Nimbli portal screens on top of this backend.
It covers everything that changed or is new:

| # | Screen | What it does |
|---|---|---|
| 1 | **Fetch Data → Website** | Paste any page link, see what was found, tick tables, save them to the survey |
| 1a | **Fetch Data → Uploads** | Pick files, send them straight to S3, review the tables found, save them; then Clean, master and Merge like Website tables |
| 2 | **Fetched Data → Website tables** | List saved website tables, clean them, rename them |
| 3 | **Merge Data** | Website tables can now be merged with Census/HMIS |
| 4 | **Auto refresh** | A survey refreshes itself on a schedule; runs, PDF reports, sources |
| 5 | ~~Notifications~~ | **Removed 2026-12-02.** Show refresh results from the runs list instead (§4) |
| 6 | **Nima (assistant chat)** | Ask questions about the survey, approve proposed changes, previous chats |

Full field lists and a "Try it out" button for every endpoint are in the live API docs:
`https://<host>/etl/docs`.

---

## 0. Basics (read first)

### Base URL
The API is deployed under `/etl`. Every path below is relative to it:
`POST /scrape/scan` means `POST https://<host>/etl/scrape/scan`.

### Authentication: a signed note on every call (2026-12-16)
- Every call needs `Authorization: Bearer <note>`: a note the portal (Laravel) signs for each
  call, naming the person (`sub` = MYSQL-A `users.id`), their `role`, the `survey` and `view` /
  `edit` access. The contract (claims, keys, a test note to check against) is
  `docs/service-auth-contract.md`. Laravel calls the backend from its server, through one client
  that always attaches a fresh note, at the local address `http://127.0.0.1:<port>`: the public
  `/etl` address is being closed. The browser never calls the backend directly.
- Laravel makes a note only after its own survey rule allows the person that survey. The backend
  then refuses anything outside the note's survey.
- Refusals come as `{"detail": "<sentence>", "code": "<code>"}`:
  - `401` `auth_required` / `auth_invalid` / `auth_expired`, `503` `auth_not_configured` /
    `access_unavailable`: a setup fault. Log it, never show it raw (for `auth_expired`, make a
    fresh note and retry once).
  - `403` `survey_mismatch` / `survey_required`: the route sent the wrong survey (or none).
  - `403` `edit_required`: show "You can view this survey but not change it."
  - `403` `admin_only`: show "Only an administrator can do this."
  - `403` `not_yours`: another person's chat or proposal.
- Lists that used to show every survey need the survey now (non-admins): `GET /jobs?survey_id=`,
  `GET /datasets?survey_id=`, `GET /scrape/scans?survey_id=`, and the `/warehouse/...` reads.
- During the switch-over, put the person's old Nima `user_id` in the note as `legacy_user` (built
  from the logged-in session): their old chats then move to the note's person once. The address
  `user_id` never moves anything.
- Nima's `user_id` query parameter is read only while the portal moves to notes (with the login
  check off); with a note, the person is always the note's `sub`.
- The portal's complete list of changes (which survey and access each call's note needs, links
  the browser opens, errors to show, the switch-over) is **§11**.
- **Do not send `partner_id`** anywhere. White-label is postponed; every request works on
  Nimbli's data. (If an old screen still sends it, the server ignores it.) Responses no
  longer contain `partner_id`.

### Survey
`survey_id` (integer) is the survey the user is working in. Website saves, tables, merges,
refreshes and chats all belong to one survey. Send the currently selected survey.

### Errors
Errors come back with an HTTP status and a JSON body:
```json
{ "detail": "No such Website table." }
```
For `422` (bad input) `detail` is a **list**:
```json
{ "detail": [ { "loc": ["body", "message"], "msg": "String should have at least 1 character", "type": "string_too_short" } ] }
```
Show `detail` as text if it is a string; for a list, join `loc` (without the first item) + `msg`.

| Status | Meaning |
|---|---|
| 200 / 201 / 204 | OK (204 = no body) |
| 202 | Accepted: work started in the background, you get a **job** or **run** to poll |
| 404 | Not found (or belongs to someone else) |
| 409 | Conflict: already running, already decided, already saved, name taken |
| 422 | Bad input (see above) |
| 429 | Nima: a daily limit is reached (show `detail`) |
| 503 | Nima (the assistant) is unavailable right now |

### Background jobs (used by Website search, Website save, uploads, Merge)
Long work never runs inside the request. The endpoint returns **202** with a job:
```json
{
  "id": "4f2c…", "job_type": "scrape_scan", "status": "queued",
  "progress": null, "result": { "request": { "scan_id": "9b1e…", "url": "https://…" } },
  "error": null, "source_id": null, "dataset_id": null,
  "created_at": "2026-11-30T10:12:01+05:30", "started_at": null, "finished_at": null
}
```
Poll `GET /jobs/{id}` every ~2 seconds until `status` is `succeeded` or `failed`.

| `status` | Show |
|---|---|
| `queued`, `running` | spinner + `progress` text (a human sentence, e.g. "Reading file 3 of 12") |
| `succeeded` | done; details in `result` |
| `failed` | `error` (human-readable text) |

Stop polling when the user leaves the screen.

### Dates
All timestamps are ISO 8601 strings, normally with a time zone offset (`2026-11-27T15:28:35+05:30`).
If one comes without an offset, it is **UTC**. Show them in the user's local time.

---

## 1. Fetch Data → Website (search a page, save tables)

### The flow
```
[1] User pastes a link ──► POST /scrape/scan ──► job (202)
[2] Poll GET /jobs/{job_id} until done            (a search takes 5 s – 10 min)
[3] GET /scrape/scans/{scan_id} ──► review screen: tables, files, text, problems
[4] User ticks tables, fills pickers ──► POST /scrape/scans/{scan_id}/import ──► job (202)
[5] Poll GET /jobs/{job_id} until done ──► "Saved N tables"
[6] Next: Fetched Data → Website tables → Clean (section 2), then Merge (section 3)
```
Nothing is stored in the survey until step 4. Unsaved searches expire after 24 hours.

### 1.1 Start a search
`POST /scrape/scan`
```json
{ "url": "https://example.gov.in/district-report", "include_files": true, "render": "auto" }
```
| Field | Type | Notes |
|---|---|---|
| `url` | string, required | Any public page, or a direct link to a file (CSV, Excel, PDF, Word, ZIP) |
| `include_files` | bool, default `true` | Also download and read files the page links to |
| `render` | `"auto"` (default) \| `"always"` \| `"never"` | Open the page in a hidden browser. `auto` = only when needed. Leave at `auto` unless the user picks otherwise |

Reply: **202** + job (`job_type: "scrape_scan"`). The scan id is in the job **right away**:
`job.result.request.scan_id`. Keep it; it's what you navigate to.

Errors: `422` for an address that can't be searched (e.g. not http/https, private address).

### 1.2 Wait
Poll `GET /jobs/{job_id}`. Show `progress`. Searches with a browser or many files can take
minutes (hard limit 10 minutes). While waiting, you can also show the scan itself
(`GET /scrape/scans/{scan_id}`, `status: "running"`).

### 1.3 Recent searches (optional list screen)
`GET /scrape/scans?limit=20` (1–100)
```json
[ { "scan_id": "9b1e…", "url": "https://…", "status": "done",
    "created_at": "…", "expires_at": "…", "summary": { … } } ]
```
Scan `status`: `running`, `done`, `failed`, `importing`, `imported` (everything ticked was saved), `expired`.

### 1.4 Review screen
`GET /scrape/scans/{scan_id}` returns the **manifest**:
```json
{
  "scan_id": "9b1e…", "url": "https://…", "final_url": "https://…", "status": "done",
  "rendered_in_browser": false, "error": null, "job_id": "4f2c…",
  "created_at": "…", "finished_at": "…", "expires_at": "…", "summary": { … },
  "tables": [ TableFinding, … ],
  "files":  [ FileFinding, … ],
  "text":   [ TextFinding, … ],
  "blocked": [ { "what": "https://…/report.pdf", "code": "captcha",
                 "message": "The site asks for a CAPTCHA.", "suggestion": "…" } ]
}
```

**Show on the screen:**
1. Header: `final_url`, `status` badge, "opened in a browser" badge when `rendered_in_browser`,
   dates, and `error` in red if present.
2. **Problems** (`blocked`): one yellow notice per entry: `message` (+ `suggestion` if any). `code` values:
   `bot_protection`, `captcha`, `login_required`, `form_gated`, `needs_browser`,
   `browser_unavailable`, `browser_failed`, `private_address`, `too_large`, `timeout`,
   `slow_response`, `too_many_files`, `unsupported`, `http_error`, `fetch_failed`,
   `certificate_error`, `robots_disallowed`. Just show the message; don't hard-code texts.
3. **Tables found**: one row/card per `tables[]` item, with a tick box (see below).
4. Files (`files[]`) and Text (`text[]`): read-only lists.

**TableFinding**
```json
{
  "finding_id": "a1b2…",
  "kind": "html_table",
  "title": "District-wise institutional deliveries",
  "default_name": "example.gov.in - District-wise institutional deliveries",
  "rows": 38, "columns": 6,
  "column_names": ["S.No", "District", "2019-20", "2020-21", …],
  "preview": [["1", "Araria", "12345", …], …],
  "suggested": "keep",
  "imported_dataset_id": null,
  "parent_id": null,
  "locator": { … },
  "signals": {
    "joinable": { "place_column": "District", "state_column": null, "level": "district",
                  "matched": 37, "total": 38, "unmatched": ["Kaimur (Bhabua)"] },
    "proposal": { "choices": { "place_column": { "value": "District", "how": "rule",
                                                 "evidence": "37 of 38 places match the district list" } },
                  "needs": ["state", "year"], "years": [], "fill": {}, "matched": 37, "total": 38,
                  "part_note": null },
    "live": null
  }
}
```
| Field | Use |
|---|---|
| `kind` | `html_table`, `rendered_table`, `embedded`, `file_table`, `pdf_table`, `docx_table`, `feed` (data feed behind a chart) |
| `suggested` | `"keep"` → **tick by default**; `"skip"` → leave unticked |
| `imported_dataset_id` | not null → already saved: show "already saved" and **disable** the tick box |
| `preview` + `column_names` | first rows, for a small preview table (rows are arrays in column order) |
| `signals.joinable` | the backend's guess of the district/state columns. Show "37 of 38 places match a district (column "District")". Use `place_column` / `state_column` as **picker defaults**. **Can be `null`** (no place column found; `signals` itself can be null too): leave the pickers empty |
| `signals.proposal` | the server's choice for **every Save field** of this table (see "One-line Save" in §1.5). Can be `null` (the proposal failed): then show the full form |
| `signals.live` | present → this is a **live feed** (section 1.6) |
| `parent_id` | for tables read from a file: the file's `finding_id` |

Buttons per table:
- **See all rows**: `GET /scrape/scans/{scan_id}/findings/{finding_id}/rows?limit=50&offset=0`
  (limit up to 1000) → `{ "total": 38, "columns": [...], "rows": [ {col: value}, … ] }`
- **Download CSV**: link to `GET /scrape/scans/{scan_id}/findings/{finding_id}/download`
  (file download; for a file finding it is the file as fetched).

**FileFinding**: `{ finding_id, name, url, content_type, bytes, extracted, flags[], produced[] }`
(`produced` = finding ids of the tables read from it; `flags` e.g. `scanned`, `timeout`, `zip_truncated`,
`too_big` (an Excel workbook whose sheets unpack past the read limit: not read)).
**TextFinding**: `{ finding_id, title, source, characters, snippet }`.

**Discard**: `DELETE /scrape/scans/{scan_id}` → 204 (only for searches that weren't saved).

### 1.5 Save the ticked tables (ordinary tables)
**One-line Save (2026-12-15).** The server proposes every Save choice for every table, so the
screen is **one block per ticked table**, not a form. `signals.proposal`:
```json
{ "choices": { "<Save field>": { "value": "…", "how": "rule" | "assistant", "evidence": "…" } },
  "needs": ["year"], "years": ["2023", "2024 (till April)"], "fill": { "year": { "filled": 8, "left_empty": 0 } },
  "matched": 37, "total": 38, "part_note": "till April" }
```
- **Draw each choice on one line** with its `evidence` ("37 of 38 places match the district list").
  `how: "assistant"` choices get a badge **"assistant's guess — check"**; `rule` choices need none.
- **`needs`** lists choices nothing could settle (`place_column`, `state`, `year`, `columns`,
  `indicator_column`: a table with years as headings that repeats each place, so something must say
  what each row is; a table of states has no district column and needs `place_column`): show
  **"needs a choice: the year"** on that block, and **block Save** (message "1 table needs a choice")
  until the user opens **Change…** and picks it, or unticks the table.
- **Change…** opens the form below, filled from the proposal. Save then sends that table's form.
- **Save sends one item per table**: the proposal's `choices` as the item's fields (a choice's
  key is the item field; `choices.year_column` with value `"(column headings)"` is sent as
  `years_in_headings: true` and no year column). Nothing is saved until the user presses Save.
- `choices.fill_merged` (`["state","year"]`): the table's merged State / Year cells are filled
  at Save (the user sees "filled from merged cells: 15,842 rows" as its evidence). `years` shows
  what was found; a part year reads `2024 (till April)`.
- Years are kept as written: `2019` (calendar), `2019-2020` (April–March), `2024 (till April)`
  (part year). Show them as they are; the Dashboard never compares a part year or a calendar year
  with an April–March year.

`POST /scrape/scans/{scan_id}/import` (**one request for all ticked tables**)
```json
{
  "survey_id": 7,
  "items": [
    {
      "finding_id": "a1b2…",
      "name": "Bihar district deliveries",
      "place_column": "District",
      "state_name": "Bihar",
      "year": "2020-2021",
      "columns": ["2020-21"]
    }
  ]
}
```
Per ticked table, the user fills in a small form. Defaults come from `signals.joinable`.

| Field | Picker | Notes |
|---|---|---|
| `name` | text, default `default_name` | Max 200 characters. Becomes the column-name prefix after Merge, so the same table across years should keep one name |
| `place_column` | drop-down of `column_names`, default `joinable.place_column` | The column with district names |
| **State**: `state_column` **or** `state_name` | radio: "from a column" (drop-down of `column_names`, default `joinable.state_column`) / "one state for all rows" (drop-down of state names) | Send one of the two |
| **Year**: `year` **or** `year_column` | radio: "one year for all rows" (drop-down from `GET /warehouse/web/years`, e.g. `"2019-2020"`) / "from a column" | Send one of the two |
| `indicator_column` | optional drop-down | Only for "long" tables (one row per district per indicator, e.g. NFHS) |
| `columns` | optional multi-select of `column_names` | Value columns to keep; omit = keep all |
| `fill_merged` | optional `["state","year"]` | Fill state / year cells merged in the source from the table's own labels. Needs the district column, plus the state column for `"state"` and the year column for `"year"` (else 422 "Filling merged cells needs the … column.") |
| `years_in_headings` | optional boolean | The kept columns' headings are the years (`2019-20`, `2020-21`): send **no** `year` or `year_column`; every kept heading must be a year (else 422 naming it) |

`GET /warehouse/web/years` → `["1990", "1990-1991", …, "2026", "2026-2027"]` (calendar years
and April–March years; calendar first).

Reply: **202** + job (`job_type: "scrape_import"`). Poll it. **Disable the Save button while
saving.** A second click sends a second save and gets a 409.

On `succeeded`, `job.result.items` has one entry per table:
```json
{ "finding_id": "a1b2…", "web_table_id": "c3d4…", "dataset_id": "…",
  "rows": 38, "values": 37, "replaced": false, "kept_years": [] }
```
Show "Saved N table(s): 37 values …". `replaced: true` means an earlier save of the same page +
table + year was replaced (another year is added beside it, not replaced). A table whose years
come from the data (a year column, or years as column headings) replaces **only the years this
save holds**; earlier years it doesn't show stay, listed in `kept_years` (e.g. `["2018-2019"]`).
Show it as "Kept earlier years: 2018-2019" when it isn't empty.

Errors on the POST: `409` (scan is already being saved, or a table was already saved),
`404` (scan expired/deleted), `422` (bad fields).

### 1.6 Live feeds (dashboards like ABDM, PM-JAY)
Some pages draw their charts from data feeds. These findings have `signals.live`:
```json
"live": {
  "name": "…", "suggested_name": "ABHA numbers created",
  "summary": "ABHA numbers — 36 states, drills down to districts",
  "level": "state",
  "indicators": { "abhaCount": "count", "linkedPct": "rate" },
  "labels": { "abhaCount": { "name": "ABHA numbers created", "how": "page",
                             "evidence": "Overall 98,97,53,978" } },
  "sample": [ { "place": "Bihar", "values": { "abhaCount": 81234567 } } ],
  "dropped": ["Unknown"],
  "code_list": false,
  "replay": "http",
  "needs_token": false
}
```
**Review screen:** show a "live feed" badge, `suggested_name` and `summary`.
- `code_list: true` → it's the page's state drop-down, not data: show a warning, leave unticked.
- `replay: "browser"` → badge "read through the browser".
- Findings with `kind: "feed"` but **no** `live` are feeds without places (trends, filter lists).
  List them under "Other data feeds" and leave them unticked.
- Put live feeds first.

**Save form for a live feed:** no district/state/year pickers. Place, level and date come
from the feed. Show:
- **Name**: default `suggested_name` → `name` → `default_name`.
- **One row per figure** (`indicators` keys): a "keep" tick box, a name box (default
  `labels[field].name` or the field name), and a kind drop-down `count | rate | unknown`
  (default `indicators[field]`).
- Where the name came from (`labels[field].how`):
  - `"page"`: "from the page", with `evidence` as a tooltip;
  - `"assistant"`: "assistant's guess, check";
  - no label: "type a name".
- `sample` as an example ("Bihar 81,234,567").

Item to send:
```json
{ "finding_id": "e5f6…", "name": "ABHA numbers created",
  "indicators": { "abhaCount": { "name": "ABHA numbers created", "kind": "count", "keep": true },
                  "linkedPct":  { "name": "Linked %", "kind": "rate", "keep": false } } }
```
Only `count` figures are ever added up; rates are never summed.
Each later save or refresh of the same feed adds a dated **snapshot**.
On the result, `states_failed` (list) means some states couldn't be read this time.

---

## 1a. Fetch Data → Uploads (files from the user's computer)

Replaces the old Upload tab (`POST /ingest/upload`, now deprecated: it kept the file as a table
of its own that couldn't be cleaned, merged or shown on the Dashboard). An uploaded file now
goes through the same review and Save as a Website search, and its tables become **uploaded
tables** of the survey: Clean, master, Merge and the Dashboard work as for Website tables.

### The flow
```
[1] User picks files ──► POST /uploads ──► one upload link per file (201)
[2] Browser sends each file straight to S3 with its link (in parallel; no server of ours involved)
[3] POST /uploads/{upload_id}/start ──► job (202)            (409 = a file didn't arrive: resend or skip it)
[4] Poll GET /jobs/{job_id} until done                        (reading takes seconds to a few minutes)
[5] GET /uploads/{upload_id} ──► review screen: tables grouped by file
[6] User ticks tables, fills pickers ──► POST /uploads/{upload_id}/import ──► job (202)
[7] Poll the job ──► "Saved N tables"
[8] Fetched Data → Uploaded tables → Clean + master (§1a.8), then Merge (§1a.9)
```
Nothing is stored in the survey until step 6. A batch nobody saved from expires after 24 hours
(the files themselves stay in S3).

### 1a.1 Picking files
A file input with `multiple`. Show this label under it, word for word:

> CSV, Excel, JSON, PDF, Word or ZIP · up to 20 files · 50 MB each

`accept=".csv,.tsv,.xls,.xlsx,.xlsm,.json,.pdf,.docx,.zip"`. The server checks all of this
again (below), so the label is a courtesy, not the check.

### 1a.2 Ask for upload links: `POST /uploads`
```json
{ "files": [ { "name": "district_data.csv", "size": 48213 } ] }
```
`name` and `size` (bytes) as the browser reports them (`file.name`, `file.size`). No survey here;
it is given at Save.

Reply **201**, one entry per file **in the same order**:
<!-- response: POST /uploads -->
```json
{
  "upload_id": "1f3081e3-538b-429e-812a-23e609fad25b",
  "expires_at": "2026-12-15T11:14:35",
  "files": [
    { "file_id": "5238e13e-14b5-486a-90d1-bed4fa1eff96",
      "name": "district_data.csv",
      "upload": { "url": "https://<bucket>.s3.amazonaws.com/",
                  "fields": { "key": "nimbli-uploads/1f3081e3-…/1-district_data.csv",
                              "x-amz-algorithm": "AWS4-HMAC-SHA256",
                              "x-amz-credential": "AKIA…/20261214/ap-south-1/s3/aws4_request",
                              "x-amz-date": "20261214T111607Z",
                              "policy": "eyJleHBpcmF0aW9uIjog…",
                              "x-amz-signature": "5c12c7ad…" } } }
  ]
}
```
Send `fields` exactly as received: their names and number can change (S3 adds
`x-amz-security-token` with temporary credentials). `name` is the cleaned name the file is shown and stored under (folders, control characters and
leading dots dropped, at most 120 characters). Show that one from now on.

| Status | `detail` (show as is) |
|---|---|
| 413 | "district_data.csv is larger than 50 MB." |
| 415 | A kind of file that can't be read, naming it; pictures get "Pictures can't be read yet. Upload the spreadsheet, or a PDF whose text can be selected." |
| 422 | "Pick at least one file.", "Upload at most 20 files at once.", "district_data.csv is empty.", "Two files are named district_data.csv; rename one." |
| 429 | "Too many uploads are waiting to start; try again in a while." |
| 503 | Storage can't be reached right now (also on start). Try again later. |

### 1a.3 Send each file to S3
For each file, a `multipart/form-data` POST to its `upload.url`: every entry of `upload.fields`
first, then the file as field `file` (**last**: S3 ignores fields after the file). Don't add
headers. All files at once:
```js
async function sendToStorage(upload, file) {
  const form = new FormData();
  for (const [k, v] of Object.entries(upload.fields)) form.append(k, v);
  form.append("file", file);                       // last
  let res;
  try { res = await fetch(upload.url, { method: "POST", body: form }); }
  catch { throw new Error("no answer from storage (network or CORS)"); }
  if (!res.ok) {                                   // S3 answers in XML: show its <Message>
    const xml = await res.text();
    throw new Error((xml.match(/<Message>([^<]*)<\/Message>/) || [, `storage answered ${res.status}`])[1]);
  }
}
const results = await Promise.allSettled(created.files.map((f, i) => sendToStorage(f.upload, picked[i])));
```
- S3 answers **204** on success.
- The link is for that file only and lasts **15 minutes**. S3 itself refuses another name or
  a bigger file.
- The file never goes through Laravel or our API.
- **When one or more files fail**, list them with the reason and offer two buttons:
  - **Try again**: send the failed ones again with the same links, while they still work.
    After 15 minutes S3 refuses them ("Policy expired"): then start over with `POST /uploads`.
  - **Skip and continue**: start without them (`skip`, §1a.5).
- **A `fetch` that throws** (no answer at all) is almost always the bucket's CORS rule. Say so:
  "check the bucket's CORS rule".
- On a developer machine with no bucket, `url` points at our own API
  (`…/uploads/{upload_id}/files/{file_id}/local`) and `fields` is `{}`. The same code works
  there; production always gets S3.

### 1a.4 The bucket's settings (once, by whoever runs the bucket)
**CORS.** The portal's page posts to the bucket from another site, so the bucket must allow `POST`
from the portal. Saving CORS **replaces every rule already there**, so keep the existing
`GET`/`HEAD` rule and add the second one (S3 → the bucket → Permissions → Cross-origin resource
sharing):
```json
[ { "AllowedOrigins": ["*"], "AllowedMethods": ["GET", "HEAD"], "AllowedHeaders": ["*"] },
  { "AllowedOrigins": ["https://<portal host>"], "AllowedMethods": ["POST"],
    "AllowedHeaders": ["*"], "MaxAgeSeconds": 3000 } ]
```
Without it the file can still land in S3, but the browser hides S3's answer from the page: `fetch`
throws and the user sees a failed upload. To try uploads from a local page against the real bucket,
add its address (e.g. `http://127.0.0.1:8000`) to the `POST` rule.

**Private files.** Uploads (`nimbli-uploads/`) and reports (`nimbli-reports/`) must not open
without a signed link. The steps are in `docs/deploy-guide-service-auth.md` §4.4. Nothing changes
for the portal: every S3 address our API gives is signed. Never build an S3 address yourself from a
key; it will be refused.

### 1a.5 Start reading: `POST /uploads/{upload_id}/start`
```json
{ "skip": [] }
```
`skip`: the `file_id`s of files that didn't reach storage and should be left out; omit or `[]`
when all arrived. The server checks each file really arrived.

Reply **202** + job (`job_type: "upload_read"`).

| Status | Meaning |
|---|---|
| 409 | "district_data.csv hasn't reached storage yet; send it again or skip it." Offer Try again / Skip and continue. Also: "This upload was already started." |
| 422 | A skipped `file_id` isn't in this upload, or "Every file was skipped; there is nothing to read." |
| 404 | Upload expired or deleted |
| 503 | Storage can't be reached right now. Try again later. |

### 1a.6 Wait, then the review screen: `GET /uploads/{upload_id}`
Poll `GET /jobs/{job_id}` as for a Website search (§0) and show `progress`
("Reading 3 of 7: budget.pdf"). Opening the review screen while it is still reading: the upload's
`status` is `reading` and `job_id` is set; poll that job, then read the upload again.

<!-- response: GET /uploads/{upload_id} -->
```json
{
  "upload_id": "1f3081e3-538b-429e-812a-23e609fad25b",
  "status": "done", "progress": null, "error": null, "job_id": "d8b55513f76b",
  "created_at": "2026-12-14T11:14:35", "finished_at": "2026-12-14T11:14:35",
  "expires_at": "2026-12-15T11:14:35",
  "summary": { "tables": 1, "text": 0, "files": 1, "unreadable": 0, "blocked": 0 },
  "blocked": [],
  "files": [
    { "file_id": "5238e13e-…", "name": "district_data.csv", "size": 31, "status": "read",
      "extracted": "CSV → 1 table", "flags": [],
      "link": "/uploads/1f3081e3-…/files/5238e13e-…" }
  ],
  "tables": [
    { "finding_id": "b4531b95-…", "file_id": "5238e13e-…", "kind": "file_table",
      "title": "district_data.csv", "locator": { "source": "file", "file_url": "upload:district_data.csv" },
      "rows": 2, "columns": 2, "column_names": ["District", "Beds"],
      "preview": [["Patna", "10"], ["Gaya", "12"]],
      "signals": { "joinable": { "place_column": "District", "state_column": null, "level": "district",
                                 "matched": 2, "total": 2, "unmatched": [] },
                   "proposal": { "choices": { "place_column": { "value": "District", "how": "rule",
                                                                "evidence": "2 of 2 places match the district list" },
                                              "columns": { "value": ["Beds"], "how": "rule",
                                                           "evidence": "1 columns are mostly numbers" } },
                                 "needs": ["state", "year"], "years": [], "fill": {},
                                 "matched": 2, "total": 2, "part_note": null } },
      "suggested": "keep", "default_name": "district_data.csv", "imported_table_id": null }
  ],
  "text": []
}
```
- **Upload `status`**: `uploading` (links given, not started) · `reading` · `done` · `failed`
  (show `error`) · `importing` (being saved) · `imported` (saved).
- **File `status`**:
  - `read`.
  - `unreadable`: broken, password-protected, or a scanned PDF. Show `extracted`. The other
    files still go through.
  - `skipped`: left out at start.
  - `waiting` / `arrived`: not read yet.
- **Group the tables by file** (`tables[].file_id` → `files[].file_id`). Under each file name
  show its status and an **open original** link to `files[].link`. Hide that link for a
  skipped file.
- **`link` is a path under our API** (`GET /uploads/{upload_id}/files/{file_id}`), not a full
  address. Put the portal's forwarding prefix in front of it (for example `/etl-ingest`), and
  have Laravel pass our 302 to a short-lived S3 link through to the browser. It works any time,
  also after Save. The same goes for `file_link` in §1a.8.
- **Each table is drawn like a Website search's table (§1.4).** Use the same tick box,
  `suggested`, `signals.joinable`, preview and "See all rows". Save is the **one-line Save of
  §1.5**: draw `signals.proposal` (evidence, "assistant's guess — check", "needs a choice") and send
  one item per table. There is no Download CSV link
  (no Download CSV for uploads; use **open original**). A table with
  `imported_table_id` set was already saved: show it disabled.
- **`text`** lists text found in a file (`title`, `characters`, `snippet`, `file_id`), for
  information only.
- **`blocked`** lists problems with advice, as in a search (`code`, `message`, `suggestion`).
  Example: `no_tables_in_file`.
- **See all rows**: `GET /uploads/{upload_id}/findings/{finding_id}/rows?limit=200&offset=0`.
  After Save it gives 409 "This upload was saved; open the saved tables instead." (the tables
  found are deleted then); hide the button on a saved upload. It returns:
<!-- response: GET /uploads/{upload_id}/findings/{finding_id}/rows -->
```json
{ "total": 2, "columns": ["District", "Beds"], "rows": [ { "District": "Patna", "Beds": "10" } ] }
```
- **Discard** (optional button on an unsaved upload): `DELETE /uploads/{upload_id}` → 204. It
  gives 409 while reading or saving, and once a table was saved.

### 1a.7 Save the ticked tables: `POST /uploads/{upload_id}/import`
**The same body, pickers and rules as the Website Save (§1.5).** That covers the name, district
column, state or state column, year or year column, the indicator column for long tables and
the columns to keep, and the new `fill_merged` and `years_in_headings`. `indicators` is for live
feeds and is not used here.
```json
{ "survey_id": 7,
  "items": [ { "finding_id": "b4531b95-…", "name": "District data - Beds", "place_column": "District",
               "state_name": "Bihar", "year": "2019-2020" } ] }
```
Reply **202** + job (`job_type: "upload_import"`). Lock the Save button while saving: a second
click gets a 409. On `succeeded`, `job.result` is:
<!-- response: upload_import result -->
```json
{ "items": [ { "finding_id": "b4531b95-…", "upload_table_id": "8d77eb88-…", "dataset_id": "352d688d2056",
               "rows": 2, "values": 2, "replaced": false, "kept_years": [] } ] }
```
- **`replaced: true`**: an earlier Save of the same file name + sheet/table + year in this
  survey was replaced (the user uploaded a corrected file). Another year is added beside it.
  A file for other states under the same name (Bihar's and UP's `data.xlsx`) is a separate table,
  never a replacement.
- **`kept_years`**: for a table with a Year column (or years as headings), a file with the same
  name replaces only the years it holds. Earlier years it doesn't have are kept and listed here
  (next year's `beds.csv` keeps 2018-2019 and 2019-2020). Empty when nothing was kept.
- **422**: a choice doesn't fit the table, or the table is too big. Show `detail`, for example
  "This table has N cells; keep fewer columns (the limit is 2,000,000)".
- **409**: still being read, already being saved, or already saved.

### 1a.8 Fetched Data → Uploaded tables
A list beside Website tables (§2), with the same columns.
`GET /warehouse/upload/tables?survey_id=7`:
<!-- response: GET /warehouse/upload/tables -->
```json
[ { "upload_table_id": "8d77eb88-…", "name": "district_data.csv", "file_name": "district_data.csv",
    "file_id": "5238e13e-…", "file_link": "/uploads/1f3081e3-…/files/5238e13e-…",
    "state_name": "Bihar", "state_column": null, "year": "2019-2020", "year_column": null,
    "indicator_column": null, "status": "saved", "rows": 2, "values": 2, "match_summary": null,
    "mergeable": false, "reason": "not cleaned", "quality": null,
    "created_at": "2026-12-14T11:14:35", "updated_at": "2026-12-14T11:14:35" } ]
```
- **The Page column becomes File**: `file_name`, linking to `file_link`.
- **Clean, then master**, per table or for all of them (omit `table`):
  ```
  POST /warehouse/upload/clean?survey_id=7&table=8d77eb88-…
  POST /warehouse/upload/master?survey_id=7&table=8d77eb88-…
  ```
  Both reply as the Website ones do, including `tables[].quality`. Reload the list afterwards;
  the table is then `cleaned` / `mergeable: true`.
- **Rename**: `PATCH /warehouse/upload/tables/{upload_table_id}` with `{ "name": "…" }`. Errors:
  404, 409 (name taken) and 422 (empty or too long name).
- **Quality**: `GET /warehouse/upload/quality?survey_id=7&table=…`. Rows:
  `GET /warehouse/upload/rows?survey_id=7&layer=upload_clean` (layers `upload_raw`,
  `upload_clean`, `upload_master`).

### 1a.9 Merge
The Merge screen lists **Uploaded tables** in their own section under Website tables.
- Each table gets a tick box: ticked and "ready" when `mergeable`, otherwise disabled with
  `reason`.
- Send the ticked ids as `upload_tables`:
  ```json
  { "survey_id": 7, "connectors": ["census", "hmis"], "web_tables": ["c3d4…"],
    "upload_tables": ["8d77eb88-…"], "name": "HMIS + district data" }
  ```
- One uploaded table counts as one source. A merge needs two sources in all, of any kind,
  unless a Website live feed is ticked (a live feed is enough on its own).
- With "rebuild master" ticked, call `POST /warehouse/upload/master?survey_id=…` before
  merging, as for Website tables.

### 1a.10 What changes on the Dashboard and in reports
- Uploaded figures are named `upload_<table>_<figure>` in the merged table
  (`GET /datasets/merge`), next to `web_…` ones.
- Uploaded figures are their own figure group, **"Uploaded file"**, in `GET /dashboards/{id}/figures`
  and the panels. The figure group, `meta.sources` and `meta.files` are covered in
  `docs/dashboard-frontend-guide.md` §6.6 and §10.1.
- `/kpi/aggregate` replies carry `files`: `{ "<kpi id>": ["district_data.csv"] }` for figures
  from uploaded files.
- Auto refresh never re-fetches an uploaded table. Its run report lists them under "Uploaded
  files (not refreshed)". To update one, upload the corrected file and Save it under the same
  year.

### 1a.11 Laravel routes to forward
Each one to the same path under our API, one per line:
```
POST   /uploads
POST   /uploads/{upload_id}/start
GET    /uploads/{upload_id}
GET    /uploads/{upload_id}/findings/{finding_id}/rows
POST   /uploads/{upload_id}/import
GET    /uploads/{upload_id}/files/{file_id}            (302: pass the redirect through to the browser)
DELETE /uploads/{upload_id}
GET    /warehouse/upload/tables
PATCH  /warehouse/upload/tables/{upload_table_id}
POST   /warehouse/upload/clean
POST   /warehouse/upload/master
GET    /warehouse/upload/quality
GET    /warehouse/upload/rows
```
`POST /uploads/{upload_id}/files/{file_id}/local` is for developer machines without a bucket;
don't forward it.

---

## 2. Fetched Data → Website tables

### 2.1 List
`GET /warehouse/web/tables?survey_id=7`
```json
[ {
  "web_table_id": "c3d4…", "name": "Bihar district deliveries", "page_url": "https://…",
  "kind": "table",
  "state_name": "Bihar", "state_column": null, "year": "2020-2021", "year_column": null,
  "indicator_column": null,
  "status": "saved",
  "rows": 38, "values": 37,
  "match_summary": { "matched": 37, "total": 38, … },
  "mergeable": false, "reason": "not cleaned",
  "levels": [], "indicators": null, "latest_as_of": null,
  "created_at": "…", "updated_at": "…"
} ]
```
Columns to show: Name, Page (link), Year (or, for `kind: "feed"`, "latest copy" + `latest_as_of`),
State (or for feeds `levels`, e.g. `state + district`), Values, Status, Places matched
(`match_summary.matched` of `total`), Ready to merge (`mergeable` → "yes", else show `reason`).

- `status`: `saved` (just saved), `cleaned` (ready).
- `reason` values: `not cleaned`, `no district column`, `no district matched`, `no year recognised`, `no place matched`.

### 2.2 Clean (+ master)
Per table or all tables of the survey:
```
POST /warehouse/web/clean?survey_id=7&table=c3d4…     (omit table = all)
POST /warehouse/web/master?survey_id=7&table=c3d4…
```
Call clean, then master. Both return a summary (`{ "rows": …, … }`). Then reload the list;
the table should now be `cleaned` / `mergeable: true`.
Optional body for clean: `{ "operations": [ … ] }` (omit = standard cleaning).

Data preview of a layer: `GET /warehouse/web/rows?survey_id=7&layer=web_clean&limit=50&offset=0`
(layers `web_raw`, `web_clean`, `web_master`) → `{ "total", "columns", "rows": [ {…} ] }`.
Any other query parameter filters on a real column, e.g. `&state_name=Bihar`.

### 2.3 Rename
`PATCH /warehouse/web/tables/{web_table_id}`
```json
{ "name": "New table name",
  "indicators": { "abhaCount": { "name": "ABHA numbers", "kind": "count" } } }
```
`indicators` only for live feeds (`kind: "feed"`; current values are in the list's `indicators`).
Reply includes a `note` to show. Tell the user to **merge again** so dashboard columns use the new names.
Errors: `404`, `409` (name already used in this survey), `422`.

### 2.4 State values (live feeds only)
`GET /warehouse/web/state-values?survey_id=7` (optional `indicator=…`, `history=true`)
→ `{ "survey_id": 7, "values": [ { "table", "indicator", "kind", "state_name", "year", "value", "as_of" } ] }`.
These are the sources' own state figures (latest per state and year).

---

## 3. Merge Data (website tables added)

`POST /datasets/merge` → 202 + job (`job_type: "merge"`), poll it.
```json
{ "survey_id": 7, "connectors": ["census", "hmis"], "web_tables": ["c3d4…", "e5f6…"], "name": "HMIS + NFHS-5" }
```
- On the Merge screen, list Census/HMIS as before, plus **Website tables** from
  `GET /warehouse/web/tables?survey_id=…`. Each one gets a tick box:
  - `mergeable: true`: ticked, "ready".
  - A live feed (`kind: "feed"`) with `reason: "not cleaned"`: ticked as well, "ready · cleaned on merge".
    Before merging, call `POST /warehouse/web/master?survey_id=…` once.
  - Anything else: disabled, with `reason` shown.
- A merge with only website tables is allowed.
- Uploaded tables (§1a.9) go in `upload_tables`, from their own list `GET /warehouse/upload/tables`.
- Website columns in the merged table are named `web_<table name>_<indicator>`.
- Latest merge: `GET /datasets/merge?survey_id=7&limit=1` → `{ runs: [...], total, columns: [...] , … }`.
- Since 2026-12-11, `columns` (and each row) lists only the figures **this survey** has. Before, other
  surveys' columns came along, empty. Read columns by name; a figure the survey lacks is simply absent
  (treat it as empty). A filter on a figure only another survey has returns no rows; an unknown name is a 400.
  Merge no longer refuses a survey for having too many columns.
- `/kpi/aggregate` replies now also have a `state_values` block (live-feed state figures).

---

## 4. Auto refresh (workflows)

One automatic refresh per survey. Each run does: fetch → clean/master → merge → KPIs →
compare with last run → PDF report.

### 4.1 Screen states
`GET /workflows?survey_id=7` → list (0 or 1 items).
- **Empty** → "Set up auto refresh" (4.2).
- **One** → workflow screen (4.3) for `list[0].id`.

### 4.2 Set up
1. Get a draft from what the survey already fetched:
   `POST /workflows/etl_refresh/adopt?survey_id=7` →
   `{ "draft": { "type": "etl_refresh", "survey_id": 7, "name": "…", "config": { "survey_id": 7, "sources": [ … ] }, "schedule": {…} }, "source_state": { … } }`
   `404` with a message if the survey has nothing fetched yet: offer an empty setup or tell the
   user to fetch Census/HMIS/Website data first.
2. Show the sources (label + how often) and a schedule picker.
3. Save: `POST /workflows` (201)
```json
{ "type": "etl_refresh", "survey_id": 7, "name": "Survey 7",
  "config": { …draft.config… },
  "schedule": { "kind": "daily", "time": "02:30", "weekday": null },
  "enabled": true,
  "source_state": { …from adopt… } }
```
Schedule: `kind` = `daily` | `weekly` | `manual`; `time` = `"HH:MM"` **IST** (omit/null → the
server picks a time between 01:00 and 05:00); `weekday` 0 = Monday … 6 = Sunday (weekly only).
Errors: `409` (survey already has one), `422` (setup invalid, e.g. fewer than two sources; show `detail`).

### 4.3 Workflow screen
`GET /workflows/{id}`
```json
{ "id": "…", "type": "etl_refresh", "survey_id": 7, "name": "…",
  "config": { "sources": [ { "key": "census", "label": "Census 2011", "kind": "fetch",
                             "refresh": "once", "request": { "url": "…" } },
                           { "key": "hmis", "label": "HMIS", "kind": "fetch",
                             "refresh": "recent_years", "recent_years": 2, … },
                           { "key": "web:…", "label": "example.gov.in", "kind": "web",
                             "refresh": "every_run", "tables": [ { "name": "…" } ] } ] },
  "schedule": { "kind": "daily", "time": "02:30", "weekday": null },
  "next_run_at": "…", "enabled": true, "version": 3,
  "source_state": { "census": { "last_fetched_at": "…", "last_status": "succeeded" } },
  "last_run": { …RunOut… } , "current_merge_dataset_id": "…",
  "created_at": "…", "updated_at": "…" }
```
Show the name, enabled badge, schedule text and `next_run_at`.

Sources table, one row per `config.sources[]`:
- `label`;
- what it covers: `request.url` for fetch sources, the table names for web sources;
- how often:
  - `once` → "Only once";
  - `every_run` → "Every run";
  - `recent_years` → "Latest N years, every run";
- last fetched: `source_state[key].last_fetched_at` and `source_state[key].last_status`.

Actions:
| Button | Call |
|---|---|
| Run now | `POST /workflows/{id}/run` → 202 `{ "run_id": "…", "status": "queued" }`; `409` if a run is going |
| Enable / Disable | `PUT /workflows/{id}` `{ "enabled": false }` |
| Change schedule | `PUT /workflows/{id}` `{ "schedule": { … } }` |
| Rename | `PUT /workflows/{id}` `{ "name": "…" }` |
| Remove a source | `DELETE /workflows/{id}/sources/{key}` (URL-encode the key); stored data is kept and the run won't add it back. `422` if fewer than two sources would remain |

**New in this survey** box: `GET /workflows/{id}/sources/available` → `{ "available": [ … ] }`
```json
{ "key": "…", "label": "example.gov.in", "tables": ["Table A"], "address": "https://…",
  "adds_to": null, "refresh": "every_run", "recent_years": null,
  "options": [ { "refresh": "every_run", "label": "Every run" }, { "refresh": "once", "label": "Only once" } ],
  "last_fetched_at": "…" }
```
These were fetched or saved into the survey after the refresh was set up. The next run adds
them by itself; **Add now** does it straight away:
`POST /workflows/{id}/sources` `{ "key": "…", "refresh": "every_run" }` (omit `refresh` for the suggested one;
`recent_years` 1–5 for HMIS). If `adds_to` is set, it's a new table on a page the refresh
already reads: show "new figures for <label>", no picker.

### 4.4 Runs
- List: `GET /workflows/{id}/runs?limit=20` → `RunOut[]`:
  `{ id, workflow_id, workflow_version, trigger ("manual" | "schedule"), status, summary, error, report_path, created_at, started_at, finished_at }`.
- Run `status`: `queued`, `running` (poll every 2–4 s), `succeeded`, `partial`, `failed`, `skipped`, `interrupted`.
- Detail: `GET /workflows/runs/{run_id}` → the run + `steps[]`
  (`{ position, name, status, result, warnings[], error, started_at, finished_at }`).
  Draw a step list (fetch, clean, merge, kpis, checks, report) with status and warnings.
  Runs made before 2026-12-02 may still list a `notify` step; show it like any other.
- `summary` (when finished): `first_run`, `latest_period`, `new_periods[]`, `kpi_changes[]`, `findings[]`.
  One line, e.g. "Compared with the previous run · latest period 2025-26 · 4 KPI changes".
- PDF: when `report_path` is not null, link to `GET /workflows/runs/{run_id}/report.pdf`.

### 4.5 KPI history (optional)
`GET /workflows/{id}/snapshots?group_level=india&metric_key=KPI-01&period=…&run_id=…`
→ rows `{ metric_key, metric_name, group_level, group_key, group_label, period, value, unit, source, run_id }`.
Values are per period; never add them across periods.

---

## 5. Notifications (removed 2026-12-02)

`GET /notifications` and `POST /notifications/{id}/read` no longer exist (404), and refresh
runs no longer write messages. To tell people how the last refresh went, read the runs:
`GET /workflows/{id}` (`last_run`: status, finished time, `summary`) or the runs list (§4).

---

## 5a. Dynamic dashboard (Public Sector Dashboard)

The dashboard is now built by the backend, one per survey, from whatever data it has.
**The full implementation guide is `docs/dashboard-frontend-guide.md`** (page layout, every
response field, the generic chart box, maps, clicks, chart switching, Configure, states,
checklist). The summary below is a quick reference.

| Call | Use |
|---|---|
| `GET /dashboards/{survey_id}/filters?period=&state=&district=&level=&theme=&indicator=` | Filter bar options with counts, and `defaults`. Keep filters in the page's query string. |
| `POST /dashboards/{survey_id}/view` `{"filters": {...}, "sections": [...]}` | The whole page: `findings`, `cards`, `sections.act`, `sections.explore`, `notes`, `meta`. |
| `POST /dashboards/{survey_id}/panel` `{"key", "filters", "chart"}` | One panel again, e.g. `explore.map` as `ranking` (from `alternatives`). The answer keeps the same `key` (a map drawn as a ranking stays `explore.map`), so replace that box. |
| `GET /dashboards/maps/{name}.geojson` | Map outlines in longitude/latitude for Leaflet; fetch each name once. |
| `GET /dashboards/{survey_id}/figures`, `GET|PATCH /dashboards/{survey_id}/config` | Configure screen. PATCH sends `based_on_version`; 409 = reload. |
| `POST /dashboards/{survey_id}/prepare` | Re-run preparation (202, poll `GET /jobs/{id}`); it also runs by itself after each merge. |
| `GET /dashboards/{survey_id}/export.csv` | The Explore table for the current filters. |

**Drawing:** each panel says its `renderer`: `apexcharts` → its `option` goes unchanged into
one generic ApexCharts 3.54.1 box (with three generic helpers for tooltip text, label text
and axis units); `leaflet` → its `map` payload goes into one Leaflet 1.9.4 map component
(outlines only, no background tiles); `table` → `rows`. Do not build chart-specific code;
the code for both pieces is in the full guide. The theme (text, axis, tooltip colours,
fonts) is yours; mark colours come in the option or payload. On click, a point's or area's
`filter` is merged into the filters and `/view` called again. Show each panel's `title`,
its `why` in small text, and `flags`. Cards carry `flags` too (e.g. "Includes 3 values above 100%").

**Hiding a finding:** send its `dismiss_key` (not `key`) in the config PATCH:
`{"based_on_version": n, "findings": {"<dismiss_key>": {"dismissed": true}}}`.

**Filter bar:** `/filters` lists only the states and districts with values in the chosen
period, and only the figures the survey's settings don't hide, under their configured names.

**Errors:** 404 = nothing merged ("Merge it first"); 422 = unknown period, place, figure,
panel or chart, or a period + place with no values (the text says which; show it and keep
the previous filters); 409 = settings saved by someone else meanwhile.

---

## 6. Nima (assistant chat)

The assistant is called **Nima**: use that name in the panel title, the chat bubbles and
the input placeholder (e.g. "Ask Nima…"). It also introduces itself as Nima if asked.

A chat panel for the current survey. It answers from stored data. Every number in an answer
is checked against the data. It can **propose** changes (set up/adjust auto refresh, run a
refresh, add/remove a source), which do nothing until the user presses **Approve**.

### 6.1 Endpoints
Every call carries the signed note (§0); `?user_id=…` below is read only during the switch-over.

| Call | Purpose |
|---|---|
| `POST /agent/chat?user_id=…` | Send one message, get the reply |
| `GET /agent/conversations?user_id=…&survey_id=…&limit=50` | Previous chats (sidebar) |
| `GET /agent/conversations/{id}?user_id=…&survey_id=…` | Messages of one chat |
| `POST /agent/actions/{action_id}/approve?user_id=…` | Apply a proposed change |
| `POST /agent/actions/{action_id}/reject?user_id=…` | Drop it |

### 6.2 Send a message
`POST /agent/chat?user_id=lokesh`
```json
{ "survey_id": 7, "conversation_id": "2277525bb8a9", "message": "What's new since the last refresh?" }
```
| Field | Notes |
|---|---|
| `survey_id` | The current survey. Always send it |
| `conversation_id` | `null` / omitted → a **new chat**. An id → **continue that chat** |
| `message` | 1–4000 characters |

Reply (200):
```json
{
  "conversation_id": "2277525bb8a9",
  "text": "The last refresh ran on 29 Nov …\n\n| State | Deliveries |\n|---|---|\n| Bihar | 1,234 |",
  "sources": [ { "tool": "aggregate", "summary": "Institutional deliveries by state" } ],
  "pending_action": null,
  "needs_input": null
}
```
**Always store the returned `conversation_id`** and send it with the next message.

**How long:** a reply takes 2–45 seconds. Set the request timeout to **at least 60 s**, show
"Thinking…", and disable Send until the reply arrives.

**Draw the reply:**
- `text` is **Markdown, including tables**. Render it with a Markdown renderer that supports
  GitHub tables (e.g. `marked` / `react-markdown` + `remark-gfm`). Sanitize HTML.
  When the assistant can't verify its own wording, it answers with the data itself as tables,
  starting with "Here is what the data shows:". That's expected.
- `sources`: which look-ups were used. **Don't show it to users** (backend detail; user's decision
  2026-12-08: answers only). Keep it for logs or a debug view.
- `needs_input` (list or null): the assistant needs something before it can continue:
  `[ { "field": "weekday", "label": "Which day of the week?", "options": ["Monday", "Tuesday"] } ]`.
  Show the `label`s (and `options` as quick-reply chips if present). The user's answer is
  simply the **next chat message**; there is no special endpoint.
- `pending_action` (object or null): a proposed change. Show a card (6.4).

**Errors:**
- `503` `{ "detail": "Nima is unavailable right now." }`: show it in the chat and let the user retry.
  The question is already saved even though the turn failed. In an ongoing chat, retry
  with the same `conversation_id`. If it was the **first** message of a new chat, the 503
  carries no `conversation_id`, so that chat shows up in the history list with only the
  question. Retrying (with `conversation_id: null`) starts another chat.
- `429` `{ "detail": "You have asked Nima 100 questions today, the daily limit. …" }` (or
  "Nima has reached today's usage limit. …" when the whole server's daily budget is used):
  show `detail` in the chat as it is and disable Send. Nothing was saved, so there is no
  chat to show in the history. Asking again works after midnight (IST).
- `422`: empty or too-long message.

### 6.3 Previous chats (history sidebar) and resuming
`GET /agent/conversations?user_id=lokesh&survey_id=7`
```json
[ { "id": "2277525bb8a9", "survey_id": 7, "title": "What's new since the last refresh?",
    "created_at": "2026-11-27T15:28:35+05:30", "updated_at": "2026-11-27T15:28:35+05:30" } ]
```
- Newest activity first. `title` is the chat's first question (cut to 80 characters).
- Omit `survey_id` to list chats from all surveys (each item says its own `survey_id`).
- Chats with no message are not listed. `limit` 1–200 (default 50).

**User clicks a chat:**
1. `GET /agent/conversations/{id}?user_id=lokesh&survey_id=<item.survey_id>`
   → `{ "id", "survey_id", "messages": [ { "role": "user" | "assistant", "content", "created_at" } ] }`.
   Draw them (assistant `content` is Markdown). `404` → the chat is gone: remove it from the list.
2. Set the current conversation to `id`. The next `POST /agent/chat` sends
   `conversation_id: id` **and the chat's own `survey_id`**.

**Rules the backend applies (good to know):**
- An unknown `conversation_id`, or one that belongs to another user or another survey, is
  **not an error**: the backend silently starts a **fresh chat** and the reply carries the new
  `conversation_id`. Always replace your stored id with the one in the reply.
- So: a chat continues only within its own survey. If the user switches survey, start a new
  chat (or switch the survey selector to the chat's survey).
- "New chat" button = forget the stored id and send `conversation_id: null`.
- Old proposed-change cards are not part of `messages`; they are shown only in the reply
  where they were made.

### 6.4 Proposed changes (Approve / Reject)
`pending_action`:
```json
{ "id": "act_81f…", "summary": "Change the schedule to weekly on Monday at 02:00",
  "preview": { "before": { … }, "after": { … } } }
```
Card: "Proposed change", the `summary`, an expandable `preview` (show as key/value or JSON;
it **can be `null`**, e.g. for a schedule change, so hide the section then), and two buttons.
- **Approve** → `POST /agent/actions/{id}/approve?user_id=lokesh`
- **Reject** → `POST /agent/actions/{id}/reject?user_id=lokesh`

Both return the action:
```json
{ "id": "act_81f…", "status": "approved", "summary": "…", "preview": { … },
  "result": { … }, "error": null, "decided_by": "lokesh", "decided_at": "…", … }
```
| `status` | Show |
|---|---|
| `approved` | green "Done" + link to the Auto refresh screen |
| `failed` | red, show `error` (also when the server restarted while applying it: the `error` says to check Auto refresh) |
| `rejected` | grey "Rejected" |

Disable both buttons while the call runs. Errors:
- `409`: already decided, or **out of date**. The refresh setup changed since the proposal;
  show `detail` and suggest asking again. Keep the buttons disabled.
- `404`: unknown action.

### 6.5 Example prompts (for empty chat chips)
- What's new since the last refresh?
- Show the last 5 refresh runs and how they went.
- What was the total for institutional deliveries two years ago, by state?
- Which sources does this survey use and when were they last fetched?
- Set up an automatic refresh for this survey.
- Run the refresh now.
- Change the schedule to weekly on Monday at 02:00.

---

## 7. Checklist of changes since the last frontend build

> **2026-12-15: Save without forms** — see §10 (proposals, `fill_merged`, `years_in_headings`, calendar and part years).

**Authentication (2026-12-16)**: every call needs the signed note: §11 (complete list),
§0 and `docs/service-auth-contract.md`. `/jobs`, `/datasets`, `/scrape/scans` take `survey_id`.

**Removed**
- `partner_id` query parameter on every `/workflows` and `/agent` call. Stop sending it.
- `partner_id` field in workflow responses.
- The notifications endpoints (`GET /notifications`, `POST /notifications/{id}/read`), 2026-12-02.

**New endpoints**
- Uploads (2026-12-14), §1a: `POST /uploads`, `POST /uploads/{id}/start`, `GET /uploads/{id}`,
  `GET /uploads/{id}/findings/{fid}/rows`, `POST /uploads/{id}/import`, `GET /uploads/{id}/files/{file_id}`,
  `DELETE /uploads/{id}`, and `/warehouse/upload/...` (tables, rename, clean, master, quality, rows).
- `GET /agent/conversations`: previous chats list.
- `GET /workflows/{id}/sources/available`, `POST /workflows/{id}/sources`, `DELETE /workflows/{id}/sources/{key}`.
- `PATCH /warehouse/web/tables/{id}`: rename a website table / its figures.
- `GET /warehouse/web/state-values`: live feed state figures.

**Changed behaviour**
- `POST /agent/chat`: an unknown/foreign `conversation_id` now starts a fresh chat (it used to be a 404).
  Always store the `conversation_id` from the reply.
- `GET /agent/conversations/{id}` still returns 404 for an unknown/foreign chat.
- Website Save: the state/year picked for the whole table is now stored on every row. No frontend change needed.
- Website Save: a second click while saving gets a 409, so lock the Save button.
- Live feeds: save form needs no pickers; figure names/kinds can be edited (section 1.6) and renamed later (2.3).
- Merge accepts `web_tables` and a website-only merge, and `upload_tables` (§1a.9).
- The Upload tab: `POST /ingest/upload` is deprecated. Build the new flow (§1a) instead; the file
  goes from the browser straight to S3.

**Reports (PDFs)** from the same filters (one PDF per place, background job, S3, Download +
Share): Part B of `docs/dashboard-frontend-guide.md` (§14–§21). The optional `insights` section
of `/view` (overall insights, where to focus, per-indicator insights, projections) is §6.7 there.

**Not available yet** (don't build): white-label partners, survey creation and
monitoring in the assistant (planned as later flows of the same chat).

## 8. Report and assistant: figure details (2026-12-02)

What changed in `GET /dashboard-report/options` and `POST /dashboard-report/summary`, mostly for
Website data. Census/HMIS surveys keep their figures and cards; only their insight sentences follow
the new rules below (rates rank places and show the gap from the state; a count is no longer
ranked or compared with the national figure). **Nothing was removed or renamed:**
period `key`s, figure ids, card and headline ids keep their values; new details are new fields.

**Figures (`options.figures[]`, `summary.cards[]`, `summary.headline`) gain four fields:**

| Field | Meaning | Show |
|---|---|---|
| `concept` | What the figure measures, from the indicator dictionary (`maternal_deaths`, `high_risk_share`, …) or `null` if unknown | Not needed on screen |
| `period_type` | `running_total` \| `current` \| `rate` | Not needed on screen |
| `period_text` | `"total up to 02 Dec 2026"` / `"as published on 02 Dec 2026"` when the source gives no period of its own; `null` otherwise | Under the card value, small grey text |
| `derived` | `true` for a rate the backend built from two figures (e.g. maternal deaths ÷ deliveries × 1,000) | A small "calculated" tag; `headline.definition` says from what |

`kind` (`count`/`rate`) and `direction` (`up` = higher is better, `down` = lower is better,
`neutral`) are now set for Website figures too. Derived-rate ids look like
`rate_<formula>__<table id>` (e.g. `rate_maternal_deaths_per_1000_deliveries__90`) and are
stable: safe to store as a chosen card or headline.

```json
{"id": "rate_maternal_deaths_per_1000_deliveries__90", "label": "Maternal deaths per 1,000 deliveries",
 "group": "Website", "unit": "per 1,000 deliveries", "kind": "rate", "direction": "down",
 "concept": "maternal_deaths_per_1000_deliveries", "period_type": "rate",
 "period_text": "total up to 02 Dec 2026", "derived": true, "value": 1.8567, "value_text": "1.86",
 "previous": null, "change": null, "verdict": null}
```

**Periods:** a Website-only survey whose sources give no period now reads
`"label": "Latest published (02 Dec 2026)"` (older snapshots: `"Published during 2025-2026"`).
The `key` is still the financial year (`"2026-2027"`): send it back unchanged.

**No false changes:** a running total with no period of its own (most live feeds) has
`previous`, `change` and `verdict` = `null`, no movers and no trend line. Show "—", not 0.

**Unrecognised places:** `summary.meta.unmatched` lists place names a source used that are not
in the district list (they are left out of every number), sorted by name. A state's report lists
only that state's names (and those whose state is unknown); All India lists all. Names a
state-level source could not place are not listed. Empty list = all matched. An insight sentence
says the same.

**Insights** keep the same shape (`kind`, `text`). New sentences: share of the state for counts
("East Khasi Hills holds 23% of Meghalaya's Deliveries (…)"), concentration ("3 of 11 districts
hold 52% of …"), gap from the state for rates ("… is at 3.21, worse than Meghalaya's 1.86 (a gap
of 1.35)"), unrecognised places. "Needs attention" and "vs national" now appear only for rates
(a count mostly shows which place is biggest).

**Default cards and headline:** with Website data only, derived rates come first and the
headline is a rate with a direction (e.g. maternal deaths per 1,000 deliveries).

**Assistant (`POST /agent/chat`):** reply shape unchanged. Answers now say the period as
above, rank places by rates when asked "worst / where to focus", and never show district codes.


## 9. Nima: limits and quality fixes (2026-12-08)

**New status code on `POST /agent/chat`: `429`.** A daily limit is reached: show `detail` in the
chat as it is and disable Send (see 6.2). Limits reset at midnight IST: 100 questions per person
per day, and a token budget for the whole server (both set on the server).

**No other change for the portal.** Reply shape and endpoints are unchanged. Nima now:
- keeps the last 6 questions of a chat in mind (follow-ups like "and for Bihar?" work after a
  question that needed many lookups);
- finds older refresh runs ("why did the March refresh flag Bihar?");
- answers with the data as a table when it writes a number beside the wrong place, after one
  rewrite;
- answers only the question, in plain words: no tool names, queries or "how" lines unless the user asks;
- answers faster on large surveys;
- uses the dashboard's own figures (e.g. Literacy Rate = literate ÷ people aged 7+) instead of
  making up formulas, and labels Census figures "Census 2011";
- ranks places over **every** place in the data ("top 10 districts…" used to come from only the
  first 50 districts);
- stops trying a new source's sample in time, so a reply comes back within the 60 s timeout:
  "Trying a sample of this source took longer than … seconds, so nothing was proposed."

`POST /agent/index` is no longer needed by anyone: the server fills Nima's search lists itself at
startup. It is hidden from the API docs.

**New optional field on `POST /agent/chat` replies (2026-12-08): `method`.** When Nima answers with a
query (server setting `PLATFORM_AGENT_DATA_TOOLS=query`), `method` is a list of `{explain, sql}`: how the
numbers were worked out. **Don't show it to users by default**: they get the answer only, and if they
ask "how did you get that?", Nima explains it in the chat. Use `method` for logs, audits or an admin
view. `null` otherwise. Nothing else changes.

---

## 10. Save without forms (2026-12-15): what changed for the frontend

Summary for the Laravel / portal team. Everything below is **backwards compatible**: a Save body
that doesn't use the new fields works as before. The test portal (`app/static/ui/app.js`) is a
working reference for the screens.

### 10.1 New: the server proposes every Save choice (`signals.proposal`)
Both reviews (`GET /scrape/scans/{id}` and `GET /uploads/{id}`) now give each table
`signals.proposal` (can be `null`: then show the old full form).
```json
{ "choices": { "place_column": {"value": "District", "how": "rule", "evidence": "666 of 959 places match the district list"},
               "state_column": {"value": "State", "how": "rule", "evidence": "its values are states"},
               "year_column":  {"value": "Year",  "how": "rule", "evidence": "100% of its filled values are years; found 2000 to 2024, inside the title's 2000 to 2024"},
               "columns":      {"value": ["Total Cases", "Total Deaths"], "how": "rule", "evidence": "2 columns are mostly numbers"},
               "fill_merged":  {"value": ["state", "year"], "how": "rule", "evidence": "filled from merged cells: 15,621 rows"} },
  "needs": [], "years": ["2000", "…", "2024 (till April)"],
  "fill": { "year": {"filled": 16755, "left_empty": 0} }, "matched": 584, "total": 851, "part_note": "till April" }
```
- **Screen:** one block per ticked table (not a form). One line per `choices` entry: label, `value`, `evidence`.
  `how: "assistant"` → badge **"assistant's guess — check"**. `needs` → red **"needs a choice: the year"**
  (values: `place_column`, `state`, `year`, `columns`, `indicator_column`). `years` and `matched of total` as a small footer.
- **Change…** button opens the existing form (§1.5), filled from the proposal. Once opened, that table is saved from the form.
- **Save is blocked** while a ticked table that wasn't changed still has `needs`: show
  "1 table needs a choice" (N tables need a choice). The user presses Change…, or unticks it.
- **Save sends one item per table** = the proposal's `choices` as item fields. Rule: key = item field, value = `value`,
  except `year_column` with value `"(column headings)"` → send `years_in_headings: true` and **no** year column.
  Add `finding_id` and `name`. Nothing is saved until the user presses Save; reading never saves.
- Live feeds: no proposal; unchanged (§1.6).
- The proposal arrives when reading finishes. The assistant (model) may fill some `needs` before the review is shown
  (`how: "assistant"`); with no model key the choices simply stay open.

### 10.2 New Save fields (Website `/scrape/scans/{id}/import` and uploads `/uploads/{id}/import`)
| Field | Meaning | 422 messages |
|---|---|---|
| `fill_merged: ["state","year"]` | spread a State / Year printed once over many rows to the rows it covers | "Filling merged cells needs the district / state / year column." |
| `years_in_headings: true` | the kept columns' headings are years (`2019-20`, `2020-21`); send no `year`/`year_column` | "Years in the headings means no year and no year column." · "Column 'X' is not a year, so it can't be a year heading." |

Also: `year` now accepts `2019`, `2019-2020` **and part years** `"2024 (till April)"` (error: "Year must look like 2019 or 2019-2020.").
The record card note adds "merged cells filled: state, year" when used.
Fill is skipped, not guessed, when it would be ambiguous (a district repeated inside one year with several labels):
then `needs` contains `year` and the user picks the year column/value in Change….

### 10.3 Years are kept as written (everywhere)
- `2019` calendar · `2019-2020` April–March (`2019-20`, `2019/20`, `FY 2019-20` are normalised to it) · `2024 (till April)` part year.
  Accepted from 1990 up to the current year (`2026`, `2026-2027`). "Q2 2019", "Jan-Mar", future years are not years.
- `GET /warehouse/web/years` now returns **both kinds**: `["1990","1990-1991",…,"2026","2026-2027"]` (use it for every year drop-down).
- Treat `year` as a **free string up to 40 characters** (it was 9). Don't parse it as a number; show it as is.
- `GET /warehouse/web/tables`, `/warehouse/upload/tables`: `year` can be any of the three forms; `year_column` can be
  `"(column headings)"` (show "years in the headings"). `reason: "no year recognised"` means no row of the cleaned
  table had a readable year; **Clean again** after a fix, the saved rows are not lost.

### 10.4 Tables that run over pages are one table
A PDF/Word table that continues on following pages (same headings, consecutive pages) is **one** `tables[]` entry.
- `locator`: `{"source":"file","file_url":…,"joined":true,"title":…,"headings":[…],"pages":[1,347]}` (not-joined tables keep `page`/`table_index`).
- Show `title` as given (the first text line of the first page); a fallback title reads "<file> - pages 1–347".
- Re-uploading the same file with more pages and saving **replaces** the earlier table (`replaced: true`); years only the earlier file had are kept (`kept_years`).
- PDF labels printed once in a tall merged cell (a year or state over many rows) are placed on a row inside their block; the fill then spreads them.

### 10.5 Dashboard, reports, Nima: years of different kinds
Spec: `docs/superpowers/specs/2026-12-15-save-without-forms-design.md` §9.
- **Period filter** (`GET /dashboards/{id}/filters` → `periods`): lists `2019`, `2019-2020`, `2024 (till April)` separately; show `label`.
  A period with no HMIS data now reads **"… (no HMIS data)"** (was "(Website data only)"). Match on `key`, never on the label text.
- "Previous year", trends, findings and PDF reports compare a year only with years **of the same kind**.
  A **part year is never compared** (no "change" finding, no projection point); it is shown labelled.
- **Merge** (`POST /datasets/merge`): when the merged tables' years mix kinds, the merge record's `notes` say
  "Years written two ways (2019 and 2019-2020) were not joined on year: …". Calendar and April–March years never join on year.
- **Nima**: answers add cautions ("2024 is a part year (till April); don't compare it with full years." and
  "Calendar years (2019) and April–March years (2019-2020) are different periods."). No API change.

### 10.6 Clean fix (no API change)
Clean no longer turns a Year column into numbers (`2000` → `2000.0`) or blanks a part year. Tables saved before the fix
only need **Clean + master** pressed again.

### 10.7 Deploy notes (backend team)
- **Migration `b4d82f6e1a93`** widens `year` to 40 characters on `web_tables`, `web_clean`, `web_master`, `upload_tables`,
  `upload_clean`, `upload_master`. Apply it before part years are saved on Postgres (`alembic upgrade head`; applied by hand).
- Settings: `PLATFORM_SCRAPE_SUGGEST_CHOICES` (default true; the assistant fills open choices), `PLATFORM_SCRAPE_SUGGEST_CHOICES_MAX` (20 tables per reading).
- **Known limits:** Auto refresh does not yet remember `fill_merged` / `years_in_headings` for Website tables; joined tables cannot be un-joined;
  a long part note (over 40 characters) fails to save on Postgres.


## 11. Authentication (2026-12-16): what the portal changes

The backend now refuses every call that doesn't carry a **signed note** from the portal. This
section is the portal team's complete list of changes. The note's exact format (claims, keys,
a test note) is in `docs/service-auth-contract.md`; the design and reasons are in
`docs/superpowers/specs/2026-12-16-service-authentication-design.md`.

### 11.1 In short
```
Browser ──login cookie──▶ Laravel ──Authorization: Bearer <note>──▶ backend at 127.0.0.1
                          1. who is this? (its own login)            checks the note,
                          2. may they open survey 636? view or edit?  then refuses anything
                             (its own rule; no → 403, no note)        outside the note's survey
                          3. signs a note valid for 60 s
```
- The browser never calls the backend. Every address the browser loads is a Laravel route; Laravel
  calls the backend from its server, at the **local** address. The public `/etl` address is
  being closed (deployment guide, step 4), so anything still loaded from `https://<host>/etl/...`
  by a browser will stop working then.
- Only Laravel holds the private key. The backend holds the public half and can check a note but
  never make one.

### 11.2 What the note says
| Claim | Put in |
|---|---|
| `iss` / `aud` | `"nimbli-portal"` / `"etl"` |
| `sub` | the logged-in person's MYSQL-A `users.id`, as text (`"113"`) |
| `role` | `"admin"` for the super admin, `"user"` for everyone else; `"system"` for a background task (then `sub: "system:<task>"`) |
| `survey` | the survey the call is about (MYSQL-A `survey.id`), or `null` for a call about no survey |
| `access` | `"view"` or `"edit"`, from your survey rule; `null` exactly when `survey` is `null` |
| `iat` / `exp` | now / now + 60 |
| `jti` | a fresh UUID per note |
| `legacy_user` | optional, Nima calls only, during the switch-over: the person's old Nima `user_id` (§11.5) |

Signing in PHP (`firebase/php-jwt` 6.x, EdDSA, needs PHP's `sodium`): see the contract file §3.

### 11.3 What Laravel builds
1. **One note maker**, e.g. `ServiceNote::for(User $user, ?Survey $survey)`. It runs Nimbli's own
   survey rule first (owner, assigned user, shared workspace, parent account, admin: whatever the
   portal's real rule is) and makes **no note** for a survey the person can't open. It sets
   `access` from the same rule.
2. **One client**, e.g. `Http::etl()`, that every `/etl-ingest/...` route uses. It always attaches
   a fresh note and calls `http://127.0.0.1:<port>` (the server's local address; ask the server
   team for the port). No route calls the backend any other way.
3. **Each route passes the survey it is about**: the same number it puts in the address or body.
   A route that forwards the browser's request must still take the survey from the page's
   survey, not from what the browser sent.
4. **Background tasks** (queue workers polling jobs, report sharing) use `role: "system"`,
   `sub: "system:<task name>"` and their survey.
5. **Never** log a note, store it, or send it to the browser.

### 11.4 Which survey and access each call needs
"The survey in the call" = the `survey_id` in the address, query or JSON body (also
`config.survey_id` for Auto refresh). A call naming a different survey than the note gets
`403 survey_mismatch`. "Belongs to" = the backend looks the object up and compares its survey.
A call not listed here doesn't exist; a new endpoint is added here in the same change.

| Call | What the note must carry |
|---|---|
| `GET /health` | no note needed |
| `GET /dashboards/maps/{name}.geojson` | no note needed |
| `GET /dashboard-report/designs` | no note needed |
| `GET /dashboard-report/designs/{key}/{which}.png` | no note needed |
| `GET /connectors` | any valid note (`survey` may be null) |
| `GET /census/districts` | any valid note (`survey` may be null) |
| `GET /census/geosearch` | any valid note (`survey` may be null) |
| `GET /kpi/catalog` | any valid note (`survey` may be null); with `survey_id`, it must be the note's survey |
| `GET /ai-data/columns` | any valid note (`survey` may be null) |
| `GET /warehouse/web/years` | any valid note (`survey` may be null) |
| `GET /sources` | any valid note (`survey` may be null) |
| `POST /ingest/probe` | any valid note (`survey` may be null) |
| `POST /ingest/url` | any valid note (`survey` may be null) |
| `POST /ingest/upload` | any valid note (`survey` may be null) |
| `PUT /sectors/{sector_id}` | `sector` = the sector in the call (`survey: null`), `edit` (sector insights, `docs/sectors-frontend-guide.md`) |
| `GET /sectors/{sector_id}` | `sector` = the sector in the call (`survey: null`), `view` (sector insights, `docs/sectors-frontend-guide.md`) |
| `POST /sectors/{sector_id}/uploads` | `sector` = the sector in the call (`survey: null`), `edit` (sector insights, `docs/sectors-frontend-guide.md`) |
| `POST /sectors/{sector_id}/uploads/{upload_id}/files/{n}/local` | `sector` = the sector in the call (`survey: null`), `edit` (sector insights, `docs/sectors-frontend-guide.md`) |
| `POST /sectors/{sector_id}/uploads/{upload_id}/start` | `sector` = the sector in the call (`survey: null`), `edit` (sector insights, `docs/sectors-frontend-guide.md`) |
| `GET /sectors/{sector_id}/data/{data_id}` | `sector` = the sector in the call (`survey: null`), `view` (sector insights, `docs/sectors-frontend-guide.md`) |
| `PATCH /sectors/{sector_id}/data/{data_id}` | `sector` = the sector in the call (`survey: null`), `edit` (sector insights, `docs/sectors-frontend-guide.md`) |
| `DELETE /sectors/{sector_id}/data/{data_id}` | `sector` = the sector in the call (`survey: null`), `edit` (sector insights, `docs/sectors-frontend-guide.md`) |
| `DELETE /sectors/{sector_id}/data/{data_id}/files/{file_id}` | `sector` = the sector in the call (`survey: null`), `edit` (sector insights, `docs/sectors-frontend-guide.md`) |
| `POST /sectors/{sector_id}/data/{data_id}/rebuild` | `sector` = the sector in the call (`survey: null`), `edit` (sector insights, `docs/sectors-frontend-guide.md`) |
| `GET /sectors/{sector_id}/data/{data_id}/filters` | `sector` = the sector in the call (`survey: null`), `view` (sector insights, `docs/sectors-frontend-guide.md`) |
| `POST /sectors/{sector_id}/data/{data_id}/view` | `sector` = the sector in the call (`survey: null`), `view` (sector insights, `docs/sectors-frontend-guide.md`) |
| `POST /sectors/{sector_id}/data/{data_id}/what-if` | `sector` = the sector in the call (`survey: null`), `view` (sector insights, `docs/sectors-frontend-guide.md`) |
| `POST /sectors/{sector_id}/data/{data_id}/levers` | `sector` = the sector in the call (`survey: null`), `view` (sector insights, `docs/sectors-frontend-guide.md`) |
| `GET /sectors/{sector_id}/data/{data_id}/web` | `sector` = the sector in the call (`survey: null`), `view` (sector insights, `docs/sectors-frontend-guide.md`) |
| `GET /sectors/{sector_id}/data/{data_id}/export.csv` | `sector` = the sector in the call (`survey: null`), `view` (sector insights, `docs/sectors-frontend-guide.md`) |
| `POST /dashboards/{survey_id}/view` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `POST /dashboards/{survey_id}/panel` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /dashboards/{survey_id}/filters` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /dashboards/{survey_id}/figures` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /dashboards/{survey_id}/config` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /dashboards/{survey_id}/forecast` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /dashboards/{survey_id}/export.csv` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `PATCH /dashboards/{survey_id}/config` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `POST /dashboards/{survey_id}/prepare` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `POST /dashboards/{survey_id}/forecast` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `GET /dashboard-report/options` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `POST /dashboard-report/summary` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /dashboard-report/reports` | `survey` = the call's `survey_id` (send it), `view` |
| `POST /dashboard-report/reports` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /dashboard-report/reports/{job_id}` | `survey` = the survey the job (report job) belongs to, `view` |
| `GET /dashboard-report/reports/{job_id}/all.zip` | `survey` = the survey the job (report job) belongs to, `view` |
| `GET /dashboard-report/reports/{job_id}/files/{name}.pdf` | `survey` = the survey the job (report job) belongs to, `view` |
| `GET /dashboard-report/translations` | `role: admin` only |
| `PATCH /dashboard-report/translations/{translation_id}` | `role: admin` only |
| `GET /kpi` | `survey` = the call's `survey_id` (send it), `view` |
| `POST /kpi/aggregate` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `POST /kpi/compute` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `POST /kpi/dimensions` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /kpi/dashboard` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /kpi/indicators` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /kpi/template` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /kpi/suggestions` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `POST /kpi` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `POST /kpi/generate` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `POST /kpi/suggestions` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `POST /kpi/added` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `POST /kpi/template/match` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `PATCH /kpi/template/matches` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `DELETE /kpi/added/{kpi_id}` | `survey` = the survey the added KPI belongs to, `edit` |
| `GET /kpi/{kpi_id}` | `survey` = the survey the KPI request belongs to, `view` |
| `GET /kpi/{kpi_id}/export/pdf` | `survey` = the survey the KPI request belongs to, `view` |
| `POST /ingest/fetch` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `POST /datasets/merge` | `survey` = the survey in the call (or the page's survey when the call names none), `edit`; every `dataset_ids`, `web_tables`, `upload_tables` must be that survey's |
| `POST /datasets/merge/clean` | `survey` = the survey in the call (or the page's survey when the call names none), `edit`; without `survey_id`: admin only |
| `GET /datasets/merge` | `survey` = the call's `survey_id` (send it), `view` |
| `GET /datasets/merge/clean` | `survey` = the call's `survey_id` (send it), `view` |
| `GET /datasets` | `survey` = the call's `survey_id` (send it), `view` |
| `GET /datasets/{dataset_id}` | `survey` = the survey the dataset belongs to, `view` |
| `GET /datasets/{dataset_id}/rows` | `survey` = the survey the dataset belongs to, `view` |
| `POST /exports/csv` | `survey` = the call's `survey_id` (send it), `view` |
| `GET /jobs` | `survey` = the call's `survey_id` (send it), `view` |
| `GET /jobs/{job_id}` | `survey` = the survey the job (report job) belongs to, `view` |
| `GET /warehouse/{connector}` | `survey` = the call's `survey_id` (send it), `view` |
| `GET /warehouse/{connector}/rows` | `survey` = the call's `survey_id` (send it), `view` ; `job_id` must be that survey's |
| `GET /warehouse/{connector}/quality` | `survey` = the call's `survey_id` (send it), `view` |
| `GET /warehouse/web/tables` | `survey` = the call's `survey_id` (send it), `view` |
| `GET /warehouse/web/state-values` | `survey` = the call's `survey_id` (send it), `view` |
| `GET /warehouse/upload/tables` | `survey` = the call's `survey_id` (send it), `view` |
| `POST /warehouse/{connector}/clean` | `survey` = the survey in the call (or the page's survey when the call names none), `edit`; without `survey_id`: admin only |
| `POST /warehouse/{connector}/master` | `survey` = the survey in the call (or the page's survey when the call names none), `edit`; without `survey_id`: admin only |
| `POST /warehouse/{connector}/rebuild` | `survey` = the survey in the call (or the page's survey when the call names none), `edit`; without `survey_id`: admin only |
| `POST /warehouse/{connector}/export` | `survey` = the survey in the call (or the page's survey when the call names none), `edit`; without `survey_id`: admin only; every `job_id`, `dataset_ids` must be that survey's |
| `PATCH /warehouse/web/tables/{web_table_id}` | `survey` = the survey the Website table belongs to, `edit` |
| `PATCH /warehouse/upload/tables/{upload_table_id}` | `survey` = the survey the uploaded table belongs to, `edit` |
| `POST /scrape/scan` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `GET /scrape/scans` | `survey` = the call's `survey_id` (send it), `view` |
| `GET /scrape/scans/{scan_id}` | `survey` = the survey the Website search belongs to, `view` |
| `GET /scrape/scans/{scan_id}/findings/{finding_id}/rows` | `survey` = the survey the Website search belongs to, `view` |
| `GET /scrape/scans/{scan_id}/findings/{finding_id}/download` | `survey` = the survey the Website search belongs to, `view` |
| `DELETE /scrape/scans/{scan_id}` | `survey` = the survey the Website search belongs to, `edit` |
| `POST /scrape/scans/{scan_id}/import` | `survey` = the survey the Website search belongs to, `edit` |
| `POST /uploads` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `GET /uploads/{upload_id}` | `survey` = the survey the upload batch belongs to, `view` |
| `GET /uploads/{upload_id}/files/{file_id}` | `survey` = the survey the upload batch belongs to, `view` |
| `GET /uploads/{upload_id}/findings/{finding_id}/rows` | `survey` = the survey the upload batch belongs to, `view` |
| `POST /uploads/{upload_id}/start` | `survey` = the survey the upload batch belongs to, `edit` |
| `POST /uploads/{upload_id}/files/{file_id}/local` | `survey` = the survey the upload batch belongs to, `edit` |
| `POST /uploads/{upload_id}/import` | `survey` = the survey the upload batch belongs to, `edit` |
| `DELETE /uploads/{upload_id}` | `survey` = the survey the upload batch belongs to, `edit` |
| `POST /ai-data/fetch` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `POST /ai-data/rebuild` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `GET /ai-data/fetches` | `survey` = the call's `survey_id` (send it), `view` |
| `GET /ai-data/indicators` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /ai-data/warehouse` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /ai-data/warehouse/rows` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /ai-data/export` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /ai-data/fetches/{fetch_id}` | `survey` = the survey the Gemini fetch belongs to, `view` |
| `GET /ai-data/fetches/{fetch_id}/download` | `survey` = the survey the Gemini fetch belongs to, `view` |
| `DELETE /ai-data/fetches/{fetch_id}` | `survey` = the survey the Gemini fetch belongs to, `edit` |
| `GET /workflows` | `survey` = the call's `survey_id` (send it), `view` |
| `POST /workflows` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `POST /workflows/etl_refresh/adopt` | `survey` = the survey in the call (or the page's survey when the call names none), `edit` |
| `GET /workflows/{workflow_id}` | `survey` = the survey the Auto refresh belongs to, `view` |
| `GET /workflows/{workflow_id}/runs` | `survey` = the survey the Auto refresh belongs to, `view` |
| `GET /workflows/{workflow_id}/snapshots` | `survey` = the survey the Auto refresh belongs to, `view` |
| `GET /workflows/{workflow_id}/sources/available` | `survey` = the survey the Auto refresh belongs to, `view` |
| `PUT /workflows/{workflow_id}` | `survey` = the survey the Auto refresh belongs to, `edit` |
| `POST /workflows/{workflow_id}/run` | `survey` = the survey the Auto refresh belongs to, `edit` |
| `POST /workflows/{workflow_id}/sources` | `survey` = the survey the Auto refresh belongs to, `edit` |
| `DELETE /workflows/{workflow_id}/sources/{key}` | `survey` = the survey the Auto refresh belongs to, `edit` |
| `GET /workflows/runs/{run_id}` | `survey` = the survey the refresh run belongs to, `view` |
| `GET /workflows/runs/{run_id}/report.pdf` | `survey` = the survey the refresh run belongs to, `view` |
| `POST /agent/chat` | `survey` = the survey in the call (or the page's survey when the call names none), `view` |
| `GET /agent/conversations` | the person's own chats (`sub`) |
| `GET /agent/conversations/{conversation_id}` | the person's own chat (`sub`) |
| `POST /agent/actions/{action_id}/approve` | the person's own proposal (`sub`), `edit` on its survey |
| `POST /agent/actions/{action_id}/reject` | the person's own proposal (`sub`), `edit` on its survey |
| `POST /agent/index` | `role: admin` only |
| `POST /sources` | `role: admin` only |
| `POST /sources/seed` | `role: admin` only |
| `POST /sources/run-all` | `role: admin` only |
| `POST /sources/{source_id}/run` | `role: admin` only |

### 11.5 Calls that changed
- **Lists need the survey now** (non-admins): `GET /jobs?survey_id=`, `GET /datasets?survey_id=`,
  `GET /scrape/scans?survey_id=`, `GET /kpi?survey_id=`, `GET /workflows?survey_id=`,
  `GET /ai-data/fetches?survey_id=`, `GET /dashboard-report/reports?survey_id=`,
  `GET /datasets/merge?survey_id=`, `POST /exports/csv?survey_id=` and every `GET /warehouse/...`
  read. Without it: `403 survey_required`.
- **`POST /scrape/scan` and `POST /uploads`** take their survey from the note (there is no body
  field): make the note for the survey whose Fetch Data page the person is on.
- **Warehouse Clean / master / export / rebuild and `POST /datasets/merge/clean` without
  `survey_id`** work on every survey: admin only.
- **Nima:**
  - The person is the note's `sub`. Stop relying on `?user_id=`; it is read only while the login
    check is off and never decides who is asking once notes arrive.
  - **Old chats follow the person once.** Chats were stored under the old `user_id` (user names).
    During the switch-over, put that old value in the note as `legacy_user`, **built from the
    logged-in session, never from the browser**; the backend then moves that name's chats and
    proposals to `sub`, once. Send it on the first Nima calls after the switch (listing chats is
    enough); it does nothing for a number or for `role: "system"`.
  - Approve / reject a proposal: only the person it was proposed to, with `edit` on its survey
    (or the super admin). Others get `403 not_yours` / `edit_required`.
- **Shared report links** (WhatsApp etc.): share **your own route**. When it is opened, call
  `GET /dashboard-report/reports/{job_id}/files/{name}.pdf` from your server with a `system` note
  for the report's survey and send the person to the `Location` it answers (a 5-minute S3 link).
  Never share our address or a `presigned_url`.
- **Links the browser opens:**
  - S3 links (`presigned_url`, design preview pictures, upload `upload.url` with `fields`) go
    straight to S3 and keep working.
  - Our own addresses must go through a Laravel route: the original uploaded file
    (`GET /uploads/{id}/files/{file_id}`, a 302 to S3), the local upload stand-in
    (`POST /uploads/{id}/files/{file_id}/local`, only on servers without a bucket), map outlines
    (`GET /dashboards/maps/{name}.geojson`), report PDFs and zips. Your route calls us with a note
    and passes the answer (or its redirect) on.

### 11.6 Errors and what to show
Every refusal is `{"detail": "<sentence>", "code": "<code>"}`:

| Status | `code` | What happened | Show |
|---|---|---|---|
| 401 | `auth_required`, `auth_invalid` | no note, or a note the backend can't accept | a generic error; log it (setup fault) |
| 401 | `auth_expired` | note older than its minute | make a fresh note, retry once |
| 403 | `survey_mismatch`, `survey_required` | the route sent the wrong survey, or none | a generic error; log it (route bug) |
| 403 | `edit_required` | view-only access | "You can view this survey but not change it." |
| 403 | `admin_only` | admin endpoint | "Only an administrator can do this." |
| 403 | `not_yours` | another person's chat or proposal | "This belongs to someone else." |
| 503 | `auth_not_configured`, `access_unavailable` | the backend can't check right now | "Please try again in a moment."; tell the backend team |

Hide buttons the person can't use (Fetch, Clean, Merge, Save, Auto refresh, Approve) when your
rule gives them `view`: the backend refuses them anyway.

### 11.7 Switch-over, for the portal team
These steps line up with the deployment guide (`docs/deploy-guide-service-auth.md`):
1. The backend is deployed in **watch-only** mode: everything still works without notes, and the
   backend logs every call it would refuse.
2. Build §11.3, test it against a test server (a separate key pair made with
   `scripts/make_service_keys.py`; the published test key in the contract file is ignored by
   every server), then ship it with the real key.
3. The backend team watches the log for a full working week. Every logged refusal is either a
   route still calling without a note, a route sending the wrong survey, or a browser loading our
   address directly: fix those.
4. The public `/etl` address is closed and the backend switches to **enforce**. From then on a
   missing or wrong note is refused.
5. Later: stop sending `?user_id=` and `legacy_user`.

### 11.8 Checking your notes
- Decode test: the contract file §6 has a note and its decoded claims; your library must decode it
  with the test public key at the given "now".
- Against a test server in watch-only mode, each call writes one line to the backend log:
  `access decision=allowed …` when the note is right, otherwise the refusal code (for example
  `decision=survey_mismatch path=/dashboards/{survey_id}/view sub=113 survey=636`).
