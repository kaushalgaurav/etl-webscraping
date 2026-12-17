# File uploads: their own tables, files straight to S3 (design)

Date: 2026-12-14. Status: approved (user, 2026-12-14: "proceed with the planning"); parts 1–3 built. Replaces the uncommitted draft
`2026-12-10-file-upload-design.md` (lost from disk) and this file's earlier "uploads become Website
tables" version.

## 1. Why

The portal's **Fetch Data → Uploads** takes one file and sends it to `POST /ingest/upload`, which
saves it as a lone `ds_<id>` table: no survey, no Clean, no master, no Merge. Uploaded figures never
reach the Dashboard, KPIs, PDF reports or Nima. The reader is weak (first Excel sheet only, no
HTML-style `.xls`, UTF-8 CSVs only) and the endpoint has two safety holes (§12).

People upload facts and figures in tables, "just like we get from the websites". The user wants
uploads to work like every other source: belong to a survey, be cleaned, merged and shown, with a
fixed set of tables ("we can't create separate table otherwise there will be n number of tables").

Decisions (user):
- **2026-12-11:** one **or more** files per upload.
- **2026-12-14:** files go **straight from the browser to S3** through presigned links ("no load on
  server"); processing runs in background jobs; **the original files stay in S3, nothing is
  deleted from S3**; each saved table keeps **the link to its file in the database**; PDFs with
  text are read; **scanned PDFs are skipped for now**.
- **2026-12-14:** uploads have **their own tables**, "do not mix with the websites", and at Merge
  their figures keep **their own names**, `upload_<table>_<figure>` (option A: "this will be good to
  differentiate").

## 2. Goals

- Pick one or more files for a survey → the browser sends them straight to S3 → one background job
  reads them → one review screen lists every table found, grouped by file → tick tables, pick
  district column, state, year → one Save → each ticked table is an **uploaded table** → Clean
  (with quality score) → master → Merge → Dashboard, KPIs, PDF reports, Nima, Auto refresh.
- A fixed set of `upload_*` tables (§5), never one per upload, never a column per figure.
- Read every Excel sheet, HTML-style `.xls`, CSV/TSV in UTF-8 or Windows encoding, JSON record
  lists, PDFs with real text (tables on every page, plus page text), Word tables, ZIPs of those.
- Our API never carries a file. Originals stay in S3; each saved table records its file.
- Anywhere a figure is shown or used, an uploaded figure can be told apart from a Website one.
- Close the two safety holes of the old `POST /ingest/upload` (§12).

## 3. Non-goals

- Scanned PDFs and pictures (need OCR): listed as "scanned, no text" with advice. Later.
- Deleting anything from S3.
- Refreshing an upload automatically: there is no address to fetch again; new figures mean a new
  upload.
- State-level uploaded tables (one row per state): **district tables only** in this work, as Website
  tables are (*my call*: the state path exists only for live feeds; state tables can follow).
- Joining several files of the same layout into one table: each table is its own uploaded table.
- Changing the portal (Laravel) ourselves: the portal team gets the API and a guide section (§13).

## 4. Anti-goals (a failure even if it works)

- Upload rows, values or settings in any `scrape_*` or `web_*` table, or Website rows in an
  `upload_*` table.
- An uploaded figure shown, named or counted as a Website figure anywhere.
- A copy of the file reader, the cleaning steps, the district matching or the merge join: uploads
  reuse that code; only the tables are their own.
- A file passing through our API or Laravel; an upload link that can write anywhere but its own
  file's place, outlive 15 minutes, or take more than the size limit; our API reading a key it
  didn't create.
- An uploaded table silently overwriting a *different* table (§8).
- Auto refresh trying to fetch an upload.
- A large upload filling the server's memory: files are read one at a time.

## 5. The tables

All `upload_*`, in the same database (users query them like `census_*` / `hmis_*`), each with the
Website flow's standard columns (`models/web_base.WebTableBase`: BIGINT `id`, UUID `external_id`,
`created_at`, `updated_at`; only `external_id` leaves the database). New ORM models, one Alembic
migration (autogenerate; the user applies it).

| Table | One row per | Holds (main columns) | Like |
|---|---|---|---|
| `upload_batches` | upload | `status` (uploading · reading · done · failed · importing), `progress`, `summary`, `blocked`, `error`, `finished_at`, `expires_at` (unsaved batches only) | `scrape_scans` |
| `upload_files` | file | `batch_id`, `position`, `name` (cleaned), `size`, `content_type`, **`storage`** (`s3` · `local`), **`bucket`, `s3_key`** (or `local_path`), `status` (waiting · arrived · read · unreadable · skipped), `extracted` (the reader's description, e.g. "Excel, 3 sheets"), `flags` | the file finding |
| `upload_findings` | table or text found | `batch_id`, `file_id`, `kind` (the reader's own: `file_table` · `pdf_table` · `docx_table` · `text`; export naming and the record card's connector follow it), `title`, `locator` (`sheet` / `page` / `table_index` / `path`), `row_count`, `column_names`, `preview`, `signals`, `suggested`, `content_hash`, `storage_path` (staged Parquet), `imported_table_id` | `scrape_findings` |
| `upload_tables` | saved table | `survey_id`, **`file_id`** (→ `upload_files`: the file it came from), `finding_id`, `dataset_id` (record card), `name`, `file_name`, `source_locator`, `place_column`, `state_name` / `state_column`, `year` / `year_column`, `indicator_column`, `kept_columns`, `status` (saved · cleaned), `match_summary` | `web_tables` (minus feed columns) |
| `upload_raw` | value as found | `upload_table_id`, `row_number`, `place_text`, `state_text`, `year_text`, `column_name`, `value_text` | `web_raw` |
| `upload_clean` | cleaned value | `upload_table_id`, `raw_id`, state/district names and ids, `unique_id`, `matched`, `year`, `indicator`, `value` | `web_clean` |
| `upload_master` | value ready to merge | `upload_table_id`, `unique_id`, district/state, `year`, `indicator`, `value`, `place_key` (`d:<unique_id>`) | `web_master` |

- **The link to the file in the database** (user, 2026-12-14): `upload_tables.file_id` →
  `upload_files` (`bucket`, `s3_key`, `name`, `size`). When the same file is uploaded again and
  Save replaces the table (§8), `file_id` moves to the newest file; older files stay in S3 and in
  their batch.
- **Record card:** Save also writes a `datasets` row per table (`table_name = "upload_raw"`,
  `connector = "upload_file"`, `survey_id`, `source_ref = "upload:<file name> [sheet=…]"`), as every
  source does, so jobs, lineage and exports keep working.
- **Quality scores:** `clean_scores` (an existing table) gets a nullable `upload_table_id` beside
  `web_table_id`, in the same migration; `quality.history` / `latest_per_table` read either.
- **Record cards:** `crud/dataset._scope` / `_is_shared` treat an `upload_raw` card like a Website
  card (its rows are those of its `upload_tables` row), so `GET /datasets/{id}/rows` and per-dataset
  exports work.
- `alembic/env.py`'s `include_object` hides `census_`, `hmis_`, `dashboard_`, `ds_`, `gemini_`;
  `upload_` is not hidden: these are ORM tables managed by migrations like `web_*`.

## 6. The flow

```
Portal Uploads (pick files)
  1 ─► POST /uploads  {files: [{name, size}]}                      our API: checks, creates the batch,
       ◄─ {upload_id, expires_at, files: [{file_id, name, upload: {url, fields}}]}   one link per file
  2 ─► browser POSTs each file straight to S3 (in parallel)        no server involved
  3 ─► POST /uploads/{upload_id}/start  {skip?: [file_id]}         our API: checks each file arrived
       ◄─ 202 + job "upload_read"
  4    job: for each file, download from S3 → file reader → upload_findings (tables, text)
  5 ─► GET /uploads/{upload_id}                                    files, findings, status, summary
       GET /uploads/{upload_id}/findings/{id}/rows · /preview      a found table's rows
  6 ─► POST /uploads/{upload_id}/import  {survey_id, items: [...]} ◄─ 202 + job "upload_import"
  7    upload_tables + upload_raw + record cards → /warehouse/upload Clean → master
  8    POST /datasets/merge {survey_id, connectors, web_tables, upload_tables} → dashboard_master
       GET /uploads/{upload_id}/files/{file_id}  → 302 to the original file (any time)
       DELETE /uploads/{upload_id}               an unsaved batch's rows and staged tables (not S3)
```

### 6.1 Ask for upload links: `POST /uploads`

Body `{"files": [{"name", "size"}]}`; no survey (given at Save, as for a Website search).

1. **Names** cleaned before any use: keep the part after the last `/` or `\`, drop control
   characters and leading dots, cap 120 characters, fall back to `upload` + extension. Two files
   with one cleaned name → **422** ("Two files are named district_data.xlsx; rename one").
2. **Types** by extension against the reader's list (`files.FILE_EXTS`: `.csv .tsv .xls .xlsx
   .xlsm .json .pdf .docx .zip`); else **415** naming the file; pictures get "Pictures can't be read
   yet. Upload the spreadsheet, or a PDF whose text can be selected."
3. **Sizes:** each ≤ `PLATFORM_MAX_UPLOAD_MB` (existing, 50); ≤ `PLATFORM_UPLOAD_MAX_FILES` (new,
   20) files; ≤ `PLATFORM_UPLOAD_MAX_PENDING` (new, 50) batches waiting to start, else **429**
   (*my call*: the ETL API has no login yet; a per-person limit comes with the login work).
4. **Rows:** an `upload_batches` row (`uploading`, expires in 24 h if never saved) and one
   `upload_files` row per file (`waiting`).
5. **Keys:** `<PLATFORM_UPLOADS_S3_PREFIX><upload_id>/<position>-<cleaned name>`, prefix default
   `nimbli-uploads/`, in the reports' bucket with the same credentials (`AWS_BUCKET`, `AWS_*`; CORS
   and permissions are in place, user 2026-12-14).
6. **Links:** a presigned **POST** per file, valid 15 minutes, conditions: that exact key and
   `content-length-range` 1 … the size limit, so S3 itself refuses another key or a bigger file.
7. **201** `{upload_id, expires_at, files: [{file_id, name, upload: {url, fields}}]}`; the browser
   sends `fields` + the file as `multipart/form-data` to `url`.
8. **No bucket configured** (developer machine, tests): `url` points at our own API
   (`POST /uploads/{id}/files/{file_id}/local`, same form fields), which stores the file under
   `data/uploads/<upload_id>/`, `storage = "local"`. The rest of the flow is the same.

### 6.2 Start: `POST /uploads/{upload_id}/start`

- `head_object` per file; a missing file (404, or 403 since the key has no `s3:ListBucket`) →
  **409** naming it ("district_data.xlsx hasn't reached storage yet; send it again or skip it").
  `skip` marks files `skipped` so one failed file doesn't block the rest. Real sizes recorded.
- Batch → `reading`; job `upload_read` enqueued; **202** + job. A second start → **409**.

### 6.3 Reading (job `upload_read`)

- Files one at a time: download into memory (≤ 50 MB), `files.read_file(...)` (the Website file
  reader, unchanged) with each table staged as Parquet in `data/upload_staging/<upload_id>/` and
  scored with the same signals and suggestion, then the bytes are dropped. No copy of the file is
  kept on the server.
- An unreadable file (broken, password-protected, scanned PDF) → `upload_files.status =
  "unreadable"` with the reader's reason; the others still go through. No table in any file →
  blocked entry `no_tables_in_file` with advice.
- Its own time budget, `PLATFORM_UPLOAD_MAX_SECONDS` (new, 1800); a file not reached → "not read:
  time ran out". Unpacked bytes ≤ `scrape_total_mb` (500). Progress "Reading 3 of 7: budget.pdf".
- Runs on the shared 2-worker job pool (*my call*, as a Website search does). Startup marks a batch
  left `reading` as failed (like `reap_interrupted_scans`); expired unsaved batches are purged
  (rows and staging, never S3) at startup and when links are asked for.
- **Sharing the reading code:** the staging, scoring and finding-building steps that today live in
  `scraping/scan._Run` (`stage_table`, `add_text`) are used by both flows through a small shared
  piece that writes to whichever tables it's given; uploads call `files.read_file` directly, not
  `add_file` (which takes a `Fetched` and keeps a copy of the file). `scraping/store` takes a base
  folder so it can stage under `data/upload_staging/` (*my call on the shape*; the builder may
  choose another, but no copy). PDFs: the reader as it is (`pdfplumber`).

### 6.4 Review and Save

- `GET /uploads/{id}` gives the batch, its files (status, extracted, link) and findings grouped by
  file, in the same shapes as a Website search's answer where they overlap, so the portal's review
  screen can be reused.
- `POST /uploads/{id}/import`, job `upload_import`, **the same item fields as a Website Save**
  (finding, name, place column, state or state column, year or year column, indicator column for
  long tables, kept columns). Each ticked table → `upload_tables` (+ `file_id`), its values in
  `upload_raw` (state / year picked for the whole table also written on every row), a record card.
  Default name `"<file name> - <sheet or table>"`. Then the staging folder and unticked findings are
  deleted; the batch and its files stay (provenance; a batch with a saved table never expires).
- **Size of one table (*my call*):** Save and Clean hold a whole table in memory, which is fine for
  web pages but not for a 50 MB CSV. A table is saved only up to `PLATFORM_UPLOAD_MAX_CELLS` (new,
  2,000,000 rows × kept columns); over it the item is refused with "This table has N cells; keep
  fewer columns (the limit is 2,000,000)". Streaming Save / Clean in chunks is later work.
- **Sharing:** the Website Save's per-table steps (`scraping/importer._save_one` and helpers) are
  split so both flows call the same code with their own tables; uploads' replace rule (§8) is the
  file name, not `page_url`.

## 7. Warehouse: `/warehouse/upload`

A new connector in `modules/warehouse/router._CONNECTORS`, module `modules/upload_warehouse/`
(`schema`, `service`), with the interface every connector has (`summary`, `build_clean`,
`build_master`, `export_layer`, `is_layer_table`, `RAW/CLEAN/MASTER`), plus
`GET /warehouse/upload/tables` (like `/warehouse/web/tables`: `mergeable` / `reason`, `quality`,
`file_name`, `file_link`) and `PATCH /warehouse/upload/tables/{id}` (rename). The router's
`Connector` list, `table` parameter (today Website-only) and the Website special case in `/rows`
get their upload twins; the static `/upload/...` routes are declared before `/{connector}/...`.

- Clean (`upload_raw` → `upload_clean`) and master (`upload_master`: matched district rows with a
  year) follow the Website table rules exactly: rebuild, the Clean pop-up's operations, parse
  numbers, match districts scoped to the state, long tables folded by indicator, quality score
  saved in `clean_scores` with connector `upload`.
- **Sharing:** the table (non-feed) parts of `web_warehouse/service.py` (`_rebuild`,
  `_clean_table`, `_master_rows`, `select_tables`, list/rename, the counts) take a small "family"
  description (its models and id column) instead of naming `WebTable` / `WebRaw` / … directly: one
  code path, two families. The feed branches inside `_clean_table` / `_master_rows` are split out
  and stay Website-only. This is the largest single piece of the work.

## 8. Same file again

Save replaces a table when survey + **file name** + locator (sheet / page / table) + year match:
`district_data.xlsx` uploaded again for the same survey, same sheet, same year → that year's rows
are replaced (a corrected file); another year → added beside it; another file name → a separate
table. *My call (the Website rule; corrected files are the common case):* two unrelated files with
the same name and sheet, saved for the same year in one survey, replace each other.

*Changed 2026-12-16 (branch review):* the states count too. A table whose states (its one state,
or those in its state column) share none with the new Save's is another table, so the Bihar and
UP teams' `district_indicators.xlsx` no longer replace each other. Same states (or no state known
on either side) → replaced as before.

## 9. Merge and everything after it

- **Merge request:** `POST /datasets/merge` takes `upload_tables` beside `web_tables` (ids from
  `/warehouse/upload/tables`; needs `survey_id`). Upload rows join HMIS and Website rows on
  district + year and Census on district, through the **same join code** as Website tables
  (`merging/web_join`, taking either family).
- **Names:** `upload_<table name>_<indicator>` (snake_case, the 63-byte rule, same shortening as
  `web_column`), in `dashboard_master`'s `figures` bundle. A figure name says where it came from.
- **One shared rule** for "a figure from a table someone gave us": today about 14 modules test
  `startswith("web_")` / `COLUMN_PREFIX` (KPI aggregation counts them once per district per year,
  `/kpi/aggregate` adds their source, the Dashboard's figures and meanings, PDF reports' figures
  and rate pairing, Nima's query view and tools, analytics, store's figure order). They switch to
  one helper (e.g. `is_table_figure(name)` = Website or upload) so both kinds get the same
  treatment, and to a second helper telling which kind it is where the kind is shown.
- **Place columns:** rows that exist only because of uploaded data get `upload_state_name`,
  `upload_district_name`, `upload_state_id`, `upload_district_id` (twins of the `web_*` place
  columns); the readers of those (`dashboard_report/frame`, `kpi/service.with_web_dimensions`,
  Nima's tools and indexing, report figures, Auto refresh metrics) read either through the shared
  helper.
- **Telling them apart where it shows:**
  - Figure **group** "Uploaded file" beside "Website" (`Figure.group`, tested in ~24 places, and
    `meta.sources` in `/dashboards/{id}/view`): the places that treat "Website" figures specially
    treat both alike; the portal guide notes the new value. Dashboard notes and PDF "Notes &
    Sources" name the file (source "Uploaded file district_data.xlsx").
  - PDF notes list unmatched places of uploaded tables too (`unmatched.unmatched_places`).
  - Nima's query view: a separate `uploads` table (district × year), described as "figures from
    uploaded files"; `web` stays Website-only. The query checks are keyed on table names (~35
    places: `view`, `checks`, `hygiene`, `query_prompt`), so each rule for `web` is applied to
    `uploads` too.
  - Stable figure keys for dashboard settings: `upload:<table external_id>:<field>` (a new kind
    in `meaning.stable_key`, like `web:<…>`), recorded in `dash_column_keys` after each merge;
    `meaning`, `webinfo` and `web_join.column_labels` look uploaded tables up in `upload_tables`.
  - `/kpi/aggregate` source block names the file.
- **How many sources a merge needs (*my call*, offered to the user 2026-12-14, not overridden):**
  uploaded tables count like Website tables: each table is one source and a merge needs two
  (one uploaded table + Census, two uploaded tables, …). A single uploaded table on its own is
  refused with the existing "Merging needs at least two sources" message, naming uploaded tables.
- **Rates from two counts** (`dashboard_report/figures._pairable`): uploaded counts pair only within
  one file; never with another file or a Website table.
- The 28 fixed cards stay Census + HMIS.

## 10. Auto refresh

*My call (the smaller of two ways; the reviewer's alternative):* uploads are **not** a new kind of
refresh source (that would change the saved refresh settings, their checks, the fetch step and
the portal's Auto refresh screen). Instead:

- The refresh's merge step passes the survey's mergeable `upload_tables` along with its
  `web_tables`, so uploaded figures stay on the dashboard after every refresh; the settings check
  that counts a survey's sources counts uploaded tables too.
- Nothing is ever fetched for an upload; a new upload reaches the dashboard at the next refresh
  (or merge) without any setting.
- Auto refresh snapshots keep uploaded figures per district and year, as Website ones.
- The refresh report lists uploaded tables under "Uploaded files (not refreshed)".

## 11. Exports and sizes

- `/warehouse/upload/{layer}` row reader and the layer CSV export, as for Website layers.
- Per-dataset exports put uploaded tables under `data/exports/file/` (`upload__<name>__<id>.csv`).

## 12. The old `POST /ingest/upload`, now

Kept for now (the portal calls it), fixed, and marked deprecated: file name cleaned as in §6.1
before `save_raw_file` (today `../../x.csv` or `/tmp/x.csv` writes outside `data/raw/` when
`PLATFORM_DELETE_SOURCE_FILES_AFTER_INGEST=false`); read in chunks with the size cap applied while
reading; a plain `def` handler. Removed once the portal uses the new flow (user's call).

## 13. Portal and test portal

- **Laravel** forwards the JSON routes of §6 (`/uploads`, `/uploads/{id}`, `/start`, `/import`,
  `/findings/{id}/rows`, `/preview`, `/files/{file_id}`, `DELETE`) and `/warehouse/upload/*`, and
  the Merge screen lists uploaded tables beside Website ones (own section, tick boxes,
  `mergeable` / `reason`). The file goes from the browser to S3 (one `fetch` per file with the
  returned `fields`). Label: "CSV, Excel, JSON, PDF, Word or ZIP · up to 20 files · 50 MB each".
  `docs/frontend-guide.md` gets a section with the calls and examples.
- **Test portal** (`app/static/ui`, `test_main` only, own commit): the Upload option uses the new
  flow (local storage when no bucket), its review screen, and the Merge screen's uploaded tables.

## 14. Tests

- **Separation:** after a full upload → Save → Clean → master → Merge, no `scrape_*` / `web_*` row
  was written for it, and a Website survey's tables never appear in `upload_*`.
- **Links:** 415 `.png`; 413 past 50 MB; 422 for 21 files and for two files with one name; 429 past
  the pending cap; `../../x.csv` and `/tmp/x.csv` become `x.csv` in the key; each link's conditions
  hold its exact key and the size range.
- **Start:** 409 for a missing file (404 and 403); `skip`; second start 409.
- **Reading** (local storage): two-sheet `.xlsx` → two findings; HTML-style `.xls`; Windows-1252
  CSV; PDF with a table; a scanned PDF `unreadable` while other files still give tables; no table →
  `no_tables_in_file`; one file in memory at a time; no file bytes on the server.
- **S3** with a stubbed client (moto or botocore Stubber): presigned POST fields, `head_object` on
  start, `get_object` in the job, and **no** delete call anywhere.
- **Save:** `upload_tables` row with `file_id` → `upload_files` holding bucket + key; `upload_raw`
  values; record card; same name + sheet + year replaces (and moves `file_id`), another year adds;
  `file_link` redirects.
- **Warehouse:** Clean / master / quality / tables list for the `upload` connector, matching the
  Website results for the same table saved both ways (proves the code is shared, not copied).
- **Merge:** `upload_<table>_<indicator>` figures in the bundle, joined on district + year; a survey
  with Census + HMIS + Website + upload; the same-answers check of the bundle work still passes.
- **Downstream:** KPI aggregation counts an uploaded figure once per district per year; rates pair
  only within one file; the Dashboard and PDF notes name the file; Nima's `uploads` view table;
  stable `upload:` figure keys survive a rename.
- **Auto refresh:** an uploaded table adopted as `once`, never fetched, merged with the survey.
- **Old endpoint:** cleaned name; size cap while reading.

## 15. Open for the user

Nothing open.

## 16. Left to the builder

Exact column types and indexes of the new tables, where the S3 helpers live (the reports'
`storage.py` client can be shared), the presigned-POST details, the local-storage route's shape,
progress wording, the exact shape of the shared reading / Save / warehouse pieces (one code path,
two families of tables), and the order of the work.

**Size:** a large piece of work, planned and built in three parts, each usable on its own:
1. tables, upload links, reading, review, Save, the upload warehouse (Clean, master, quality), the
   old endpoint's fixes; 2. Merge and everything downstream (names, place columns, group, Nima's
   `uploads` view, reports, dashboard keys, Auto refresh merge); 3. the test portal and the portal
   guide.
