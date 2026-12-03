# Reports with filters and themes — design

Date: 2026-12-03. Status: draft for approval.
Replaces the PDF part of `2026-12-01-state-reports-design.md` (reportlab layout).

## Why

A Report is a PDF a person downloads and shares (on WhatsApp, by the Laravel
portal). Today's Report (`/dashboard-report/reports`, job `state_reports`) takes
only a period and a list of states, and computes its numbers and insight
sentences separately from the new dynamic dashboard (`modules/dashboard/`).
So:

- a report can't be made for a district, a theme (Health, Nutrition…) or an
  indicator, although the Dashboard has those filters;
- figures hidden or renamed in the survey's Configure still show in the PDF,
  dismissed findings still appear;
- the report's insights rank impossible values (>100%) that the dashboard
  leaves out, so the PDF can disagree with the screen just looked at.

Sambodhi also has report designs (`Sambodhi_Summary_Report_HTML/`, four
options) that the PDFs should follow in style.

## Goals

1. Report page: the **Dashboard's filters** (period, state, district, level,
   theme, indicator) plus **several places at once** → **Generate** → a
   background job writes **one PDF per place**.
2. Every number, finding, chart and note in the PDF comes from
   `dashboard.service.view` for that place and those filters, so the PDF and
   the Dashboard can never disagree. Configure applies (hidden figures, person
   labels, dismissed findings, pinned/hidden panels, chart choices).
3. The admin picks one of **four designs** (Radial Tiles, Triangles, Mosaic,
   Blocks) per Generate; the PDF uses that design's colours, font, cover art,
   top colour bar and footer.
4. Each PDF is **uploaded to S3** as soon as it's ready.
5. A **View** list of the survey's reports (this run and earlier ones), each
   with **Download**: the link opens the PDF in a new browser tab.

## Non-goals

- **Share.** The Laravel portal handles sharing; the backend only provides the
  Download link.
- Recommendations, "Voices from the field", photos, quotes: template pages
  whose text a person writes. No model writes text here, so they are left out.
- Client / partner logos and QR codes (template "Graphic Area" boxes): left
  out until files are given (see "Open").
- Deleting reports or S3 lifecycle rules.
- Copying the templates exactly. They are a style guide (theme), not a layout
  to fill in word for word.

## Anti-goals

- **No number or sentence the dashboard didn't compute.** The PDF only lays out
  `view()`'s answer; no model, no second calculation.
- **No internet while printing.** The browser that prints loads only our page;
  every other request is refused. Fonts and chart libraries ship with the code.
- **No migration.** Reports stay recorded in the `jobs` table (`result.files`).
- Printing must not wait on, or block, website Searches' browser.

## Approaches considered

PDF engine (decided with the user, 2026-12-03):

- **A. Headless Chrome via Playwright (picked).** The templates are HTML made
  for browser printing (fixed A4 sheets, CSS grid/flex, inline SVG, Work Sans).
  Chrome prints them as designed, and can draw the dashboard's own ApexCharts
  charts and Leaflet maps, so PDF charts match the screen. Playwright and
  Chromium are already installed for website Searches. Cost: Chromium on the
  server, ~300–500 MB while a report prints.
- B. WeasyPrint: partial grid/flex support (the templates would need
  reworking), no JavaScript (charts as images only), needs Pango.
- C. ReportLab (today): every page rebuilt by hand in Python; every design
  change is code.
- Rejected: wkhtmltopdf (abandoned, old CSS), xhtml2pdf (CSS 2 only), paid
  online services (survey data would leave our servers).

Where the admin starts (decided with the user): **the Report page with the
Dashboard's filters and multi-place**, not only a "Download" button on the
Dashboard (which can come later on the same backend).

Share links (discussed, then dropped by the user): sharing is Laravel's.

## Decided with the user

- Headless Chrome; PDFs generated in the background; uploaded to S3.
- View list with Download (opens in a new tab) and Share (not ours).
- Admin chooses one of the four designs; follow the theme, not the exact pages.
- Page set as proposed below (cover, At a Glance, Key Findings, Evidence in
  Brief, Notes & Sources, back cover; Recommendations dropped).

## Design

### Request

`POST /dashboard-report/reports` (202, job `state_reports`, same job type and
file endpoints as today; the request body changes):

```json
{
  "survey_id": 102,
  "filters": {"period": "2024-2025|MonthUpToMarch", "level": "district",
              "theme": "Health", "indicator": "kpi_10"},
  "places": [{"state": "Bihar"}, {"state": "Bihar", "district": "Patna"}, {"state": "All India"}],
  "all_states": false,
  "design": "blocks",
  "survey_name": "Maternal health review 2025"
}
```

- `filters` = the Dashboard's `Filters` minus `state` / `district`, which come
  from each place. Sent unchanged to `view()`.
- `places`: up to 60. `{"state": "All India"}` = the whole country.
  `all_states: true` adds every state of the survey (`scope.data_states`).
- `design`: `radial_tiles` | `triangles` | `mosaic` | `blocks`; default = the
  design of this survey's last report job, else `blocks`.
- `survey_name` (optional, ≤120 chars): the backend stores no survey names
  (surveys live in the portal's database), so the portal sends it for the
  cover. Missing → "Survey 102".
- Validation before queuing (422): the survey has merged data; at least one
  place; `design` known; `filters.period` / `indicator` known (resolve the
  first place with `scope.resolve`). A place without values for these filters
  fails on its own in the job (its entry carries `view()`'s `FilterError`
  text), the rest go on.
- The old body (`period`, `places: ["Bihar"]`, `cards`, `headline`) is no
  longer accepted. `cards` / `headline` came from the old report's own
  pickers; the cards now follow the survey's Configure, the headline follows
  `filters.indicator`.

### Job

`dashboard_report/service.run_job` keeps its shape (one place failing doesn't
stop the others, progress `"3/12 · Bihar"`, `result = {request, files}`), but
per place:

1. `data = dashboard.service.view(db, survey_id, Filters(**filters, state=…, district=…))`
   (all sections).
2. `html = render.html(data, design, survey name)`: one HTML document
   (Jinja2 templates, below).
3. `pdf_bytes = printer.pdf(html)`: headless Chrome (below).
4. `storage.put(job_id, slug, pdf_bytes)`: S3, or the local folder when no
   bucket is set.
5. The `files[]` entry: `place`, `state`, `district`, `slug`, `status`,
   `error`, `pages`, `bytes`, `period` label, `design`, `stored` (`s3` |
   `local`).

Slug: `bihar`, `bihar-patna`, `all-india` (existing `slug()`; duplicates get
`-x`). One Chrome is started per job and reused for every place; each place
gets a fresh page.

### HTML templates (`dashboard_report/templates/`)

Jinja2 (new dependency `jinja2`), autoescape on (place names come from data).

- `report.html`: the document. Pages in order (each a `.sheet`, A4,
  `break-after: page`):
  1. **Cover**: design's **coloured** front-cover art (SVG, template page
     `02_FrontCover_Colour`), year, "Survey <name>", place,
     period label, filter line (theme, indicator, level), generated date.
  2. **At a Glance**: the cards (up to 8, 4 per row, design's card colours;
     value_text, label, change / previous, flagged mark), the top finding's
     sentence as the quotable message, a "What this covers" block (place,
     period, previous period, sources from `meta.sources`, merged date).
  3. **Key Findings**: each of `view.findings` (up to 5) lettered A, B, C…:
     the finding's own chart's `panel.title` as its heading, the `sentence`,
     and its proof chart (`finding.panel`), as the Dashboard draws it in the
     finding's tile. Then a "Where to act" block with the `sections.act`
     panels (0–2: places behind on several indicators, people affected).
  4. **Evidence in Brief**: `sections.explore` panels in their order (map,
     ranking, trend, …); a `table` panel prints as a styled table (place, value,
     change, rank, flags), continuing on further pages when long, with the
     header row repeated.
  5. **Notes & Sources**: `view.notes` (flagged values, unrecognised places,
     merge date), the indicator definitions the cards carry, "Boundaries:
     Census 2011 (DataMeet), CC BY 2.5 India" when a map is shown.
  6. **Back cover**: design's **white** back-cover art (`07_BackCover_White`), survey, place, filters, generated
     time, "Figures computed by nimbli from the sources listed; no model wrote
     a number."
  Inner pages carry the design's top colour bar and a footer
  "<place> · <period> | Summary Report" + "page X of N" (Chrome's
  `footerTemplate` or CSS counters, builder's call).
  Empty parts are left out (no findings → no Key Findings page; no explore
  panels → no Evidence page).
- `designs/<design>.css` + `designs/<design>_cover.svg`, `_back.svg`: per
  design, the colour tokens (`--navy`, `--accent`, `--card-1..4`, …), the cover
  and back-cover art, and the top-bar colours, taken from the matching
  `Sambodhi_Summary_Report_HTML/Option*/` file. The shared layout lives in
  `base.css`; a design only sets tokens and art. Fixed cover elements from the
  templates (logo boxes, QR box) are not copied.
- `assets/`: `WorkSans-*.woff2` (SIL Open Font License; 300/400/500/600/700),
  `apexcharts.min.js` 3.54.1, `leaflet.js` + `leaflet.css` 1.9.4, all served
  to the page by request interception (below), never from a CDN.
- `report.js`: draws every panel with the same rules as the frontend guide
  (`docs/dashboard-frontend-guide.md` §7–8): `nimbli` helpers (tips off in
  print, data labels and axis formatting on), animations off, no click
  handlers, `chart.foreColor` / `fontFamily` from the design. Mark colours
  (good/bad green/red, map shades, highlight) are used as sent, never
  recoloured; only `Apex.colors` (the default series colours, used where the
  option sets none) take the design's palette. Leaflet maps get their GeoJSON
  inlined in the page (`dashboard.service.map_geojson`), no tiles, no zoom
  controls. When every chart and map has finished drawing, the script sets
  `window.reportReady = true`; a chart that throws is replaced by "This chart
  could not be drawn." and counted.

### Printing (`dashboard_report/printer.py`)

- Playwright sync API inside the job thread, `chromium.launch(headless=True,
  chromium_sandbox=settings.scrape_browser_sandbox)`. Its own browser, not the
  scraper's `discover_browser` / `FilteringProxy` (that guard exists for
  outside sites; this browser goes nowhere).
- The page is opened at a fixed internal address (`https://report.invalid/`)
  served by `page.route("**/*")`: the HTML and `assets/` files are fulfilled
  from memory/disk; **every other request is aborted**.
- Waits for `window.reportReady` (cap 60 s per place, then fails that place
  with "Charts did not finish drawing"), then `page.pdf(format="A4",
  print_background=True, prefer_css_page_size=True)`.
- `settings.scrape_browser_enabled = false` or Chromium missing → the
  fallback below ("Old PDF kept as a fallback"); the job's progress says
  "Report browser unavailable: simple layout. Install it with: python -m
  playwright install --with-deps chromium". Checked once at job start.
- **One report browser at a time** across jobs (a process-wide lock), so two
  report jobs plus a website Search never mean three Chromium browsers; the
  second job waits for the lock and says so in its progress.
- Page count read from the PDF for `files[].pages` (count `/Type /Page`, or
  `pypdf`, already a root dependency; builder's call).

### Storage (`dashboard_report/storage.py`)

Settings use the **same names as the Laravel portal** (unprefixed, user's
decision 2026-12-03): `AWS_BUCKET` (empty = local folder),
`AWS_DEFAULT_REGION` (default `ap-south-1`), `AWS_ACCESS_KEY_ID` /
`AWS_SECRET_ACCESS_KEY` (read by boto3 itself; the server's role works too).
Ours: `PLATFORM_REPORTS_S3_PREFIX` (default `nimbli-reports/`, because the
bucket is shared with other files) and `PLATFORM_REPORTS_LINK_SECONDS`
(default 300). Keys live only in `.env` / the server environment, never in
code, docs or git. New dependency `boto3`.

- Key: `<prefix>state/<job_id>/<slug>.pdf`, `ContentType: application/pdf`.
- Local: today's `PLATFORM_REPORTS_DIR/state/<job_id>/<slug>.pdf`.
- `put(job_id, slug, data)`, `link(job_id, slug, download: bool) -> str`
  (presigned GET with `ResponseContentDisposition` inline or attachment,
  filename `<slug>.pdf`), `read(job_id, slug) -> bytes` (for the zip).
- An upload failure fails that place ("Could not store the PDF: …"); the
  local temp file is not kept.

### Endpoints

- `GET /dashboard-report/reports?survey_id=&limit=20`: **new**. The survey's
  report jobs, newest first: `job_id`, `status`, `progress`, `created_at`,
  `design`, `filters`, `files[]` (with `url`, `presigned_url`, `expires_at`). Read from `jobs` where
  `job_type = 'state_reports'`, filtered on the payload's `survey_id` in
  Python (no JSON query, works on SQLite and Postgres), last 200 jobs scanned.
- `GET /dashboard-report/reports/{job_id}`: as today (status + `files[]` with
  `url`, `zip_url`), plus per file `presigned_url` and `expires_at` when
  stored on S3 (null locally).
- **How the frontend opens a PDF** (user asked, 2026-12-03): either open
  `url` (our stable address; it 302-redirects to a fresh presigned link; a
  proxy in between must pass the redirect to the browser, not follow it) or
  open `presigned_url` directly in a new tab (valid `expires_at`; refresh the
  list when older). For WhatsApp sharing (the portal's job) share `url` or the
  portal's own link, never a presigned URL (it dies within 7 days at most).
- `GET /dashboard-report/reports/{job_id}/files/{slug}.pdf[?download=true]`:
  S3 → **302 redirect** to a fresh presigned link (opens in the tab; the link
  in the list never expires because it always points at us). Local →
  `FileResponse` inline as today.
- `GET /dashboard-report/reports/{job_id}/all.zip`: as today, reading from S3
  or disk.
- `GET /dashboard-report/designs`: **new**. `[{key, label, colours: [..]}]`
  for the picker (label "Radial Tiles", …; colours = 4 swatches).
- `GET /options` and `POST /summary` stay unchanged (the test portal's
  Dashboard and possibly the portal use them); only the PDF path moves.

### Theme filter narrows the Dashboard and the report (user's pick, 2026-12-03)

Today `filters.theme` only narrows the extra figures findings are drawn from;
cards and the main indicator ignore it. A "Nutrition" report opening with
Health cards would confuse its reader, and the PDF must match the screen, so
`dashboard.service` changes for **both**:

- **Cards:** with a theme, only card figures of that theme (`meaning.theme`);
  if none of Configure's / the default cards are in the theme, the default-card
  rule (`figs.default_cards`) is run on that theme's figures instead.
- **Indicator:** with a theme and no `indicator`, the default headline rule
  runs on that theme's figures; an `indicator` from another theme is a 422
  (`FilterError`: "<label> is not in the <theme> theme.").
- **Findings / act panels:** candidates already follow the theme; cards and
  indicator now do too, so every finding is about the theme.
- `/filters`: `indicators` lists only the theme's figures when a theme is
  chosen; `defaults.indicator` follows.
- No theme = today's behaviour exactly.
- `docs/dashboard-frontend-guide.md` §5 / §6 say so.

### Old PDF kept as a fallback (until Chromium is confirmed on the server)

Whether production has a working Chromium is not confirmed, so
`dashboard_report/pdf.py` (reportlab) stays for now as a **fallback**: when
the browser is unavailable, a state or All India place gets the old layout
(built from `summary.build` for that state and period, with a line on page 1:
"Simple layout: the report browser is not available on this server"),
`files[].layout = "simple"`; a district place fails with the install message.
Normal output is `layout = "themed"`. Remove the fallback once Chromium runs
on the server (a later, separate change). `reportlab` stays in
`requirements.txt` anyway: `workflows/report_pdf.py` and `reports/service.py`
use it.
- `insights.py` stays (used by `/summary`).

### Test portal (`/ui`, test_main only, its own commit)

Report page: the Dashboard's filter bar (from `GET /dashboards/{id}/filters`),
a places picker (states, or districts of the chosen state, plus All India and
"All states"), a design picker with the four swatches, Generate, a progress
line, and the View list (`GET /reports?survey_id=`) with Download (new tab)
and a disabled Share.

### Docs to update

- `CLAUDE.md` "State reports" section: filters, designs, Chrome printing, S3
  settings, the new endpoints.
- `docs/dashboard-frontend-guide.md`: a short "Reports" section for the Laravel
  team (request body, polling, View list, Download = open the link; Share is
  theirs).
- `.env.example`: `AWS_BUCKET`, `AWS_DEFAULT_REGION`,
  `PLATFORM_REPORTS_S3_PREFIX`, `PLATFORM_REPORTS_LINK_SECONDS` (empty values;
  keys never written there).

### Tests

- `render.html` for each design with a fixed `view()` answer: every card
  label, finding sentence and note text appears; place names escaped; no
  `http` URL outside `report.invalid` in the document.
- `storage` with `moto` (dev dependency) or a fake client: key, content type,
  presigned link disposition; local mode when the bucket is empty.
- Router: request validation (unknown design, no places, unknown period), the
  302 to the presigned link, the history list filtered by survey.
- Job: one place failing (no values) doesn't stop the others; no browser →
  states get the simple layout, districts fail with the install message.
- Dashboard theme: cards and default indicator follow the theme; an indicator
  from another theme is a 422; no theme = unchanged answers (existing
  dashboard tests still pass).
- Printing (marked `browser`, skipped when Chromium can't launch): a real PDF
  starts with `%PDF`, has ≥ 4 pages, and the page made no outside request.

## Calls made by the author (check these)

- Design is chosen per Generate, defaulting to the survey's last one (no
  stored setting, no migration).
- Cards follow Configure; the old per-report card/headline pickers are gone.
- The old request body is not kept for compatibility.
- History list is built from the jobs table.
- Download link = our address that redirects to a 5-minute S3 link.
- `survey_name` sent by the portal (optional; "Survey <id>" otherwise).
- Theme filter narrows cards and indicator on the Dashboard too (author's
  pick, accepted with "proceed").
- Old reportlab PDF kept as a fallback until Chromium is confirmed on the
  server (author's pick, accepted with "proceed").
- Coloured front cover + white back cover for every design (no picker).
- One report browser at a time.
- Key Findings uses each finding's own chart; "Where to act" panels follow.

### Sambodhi logo (given by the user, 2026-12-03)

The black-and-red Sambodhi wordmark goes top-left on the front cover and the
back cover, where the templates put "Sambodhi logo". Three coloured covers are
dark (Radial Tiles #26327D, Triangles #364E9E, Mosaic #2E6CB0), so they use a
**reversed** copy (black letters → white, red ring kept); Blocks (#69BDD7)
and the white back cover use the original. Files:
`templates/assets/sambodhi-logo.<svg|png>` and `sambodhi-logo-reversed.<…>`
(the reversed one made from the original unless an official white version is
supplied). `Design.logo` = `"normal"` | `"reversed"` for the cover.

## Open

- Client / partner logos for the cover and back cover: none given yet.
- An official white (reversed) Sambodhi logo, if one exists; otherwise ours is
  derived from the colour file.
