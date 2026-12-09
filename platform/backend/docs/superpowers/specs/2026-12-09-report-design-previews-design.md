# Report design previews (short design)

## Why
The Report screen's template picker shows four colour swatches per design. They don't show what
the PDF will look like. The user wants a picture of each design in the picker so they can see the
look before choosing.

## What changes for the frontend
`GET /dashboard-report/designs` (portal: `/etl-ingest/report/designs`) keeps `key`, `label`,
`colours` and adds:

```json
{ "key": "blocks", "label": "Blocks", "colours": ["#26327D", "…"],
  "previews": { "cover": "https://…s3…/designs/blocks/cover-1a2b3c4d.png?X-Amz-…",
                "page":  "https://…s3…/designs/blocks/page-1a2b3c4d.png?X-Amz-…" },
  "expires_at": "2026-12-09T06:10:00+00:00" }
```

- `cover` = the coloured front cover; `page` = the first inside page ("At a Glance").
- The browser loads them straight from S3. Laravel only puts them in `<img>`. No new Laravel route.
- A missing picture is `null`; the picker then shows the swatches as today.

## Approaches considered
1. **Signed S3 links (picked by the user).** Same pattern as the PDFs; no Laravel route; small reply.
2. Backend image address: links never expire, but needs a new `/etl-ingest/...` route in Laravel
   (Laravel maps routes one by one).
3. Pictures inside the reply: nothing extra anywhere, but ~300 KB on every load.

## How
- **Making the pictures (once, by a script, committed).** New `scripts/build_design_previews.py`:
  for each of the 4 designs, render a sample report through the real pipeline (`render.html` →
  `printer.Printer`) with sample wording ("Sample survey", "Bihar", sample cards and figures), then
  turn PDF pages 1 and 2 into images with `pypdfium2` (already installed). Saved as
  `templates/designs/<key>/preview-cover.png` and `preview-page.png`, about 600 px wide. Re-run the
  script whenever a design or the layout changes. English only.
- **Upload (lazily, once per picture).** On a `/designs` call with `AWS_BUCKET` set, each picture is
  uploaded if S3 doesn't have it yet, to `<PLATFORM_REPORTS_S3_PREFIX>designs/<key>/<cover|page>-<first 8 of
  its sha256>.png` with `Content-Type: image/png` and a one-year `Cache-Control` (the name changes
  whenever the picture changes). The server remembers what it uploaded, so later calls don't
  upload or check again. An upload that fails gives `null` and a log warning, never a 500, and S3
  isn't tried again for 5 minutes (so the picker never waits on S3 timeouts). A 403 on the
  existence check (key without s3:ListBucket) just uploads.
- **Links.** Signed for 1 hour (new setting `PLATFORM_REPORTS_PREVIEW_LINK_SECONDS`, default 3600;
  PDFs keep their 300 s). The same link is reused until 10 minutes before it expires, so the browser
  can cache the image between visits.
- **Without S3 (local and test portal).** The links point at a new backend route
  `GET /dashboard-report/designs/{key}/{cover|page}.png` that serves the committed file; `expires_at`
  is `null`.
- **Docs.** `docs/dashboard-frontend-guide.md` "Design" section: the new fields and "show `previews.cover`,
  enlarge to show `page`; swatches when null". The test portal (`/ui`, test_main only) shows the
  pictures too.
- **Tests.** moto S3: first call uploads, second doesn't; a failed upload gives `null`; a missing file
  gives `null`; the local route serves the PNG and refuses unknown keys/names.

## Left to the builder
Sample wording and figures, exact image width and format, where the "already uploaded" memory lives.

## Not in scope
Hindi previews, previews of every page, changing the designs themselves.
