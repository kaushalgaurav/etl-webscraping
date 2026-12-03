# Filtered, Themed Reports Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reports made from the Dashboard's filters for many places at once, laid out in one of four Sambodhi designs, printed by headless Chrome in a background job and stored on S3, with a View list whose Download opens the PDF in a new tab.

**Architecture:** Each place's numbers come from `dashboard.service.view()` (so PDF = screen). A Jinja2 template per design turns that answer into one HTML document whose script draws the dashboard's own ApexCharts/Leaflet panels; Playwright Chromium, cut off from the network, prints it; `storage.py` puts the PDF on S3 (or the local folder when no bucket). The job and file endpoints keep the existing `state_reports` job type; the old reportlab PDF stays only as a fallback when Chromium is unavailable.

**Tech Stack:** FastAPI, SQLAlchemy, Playwright (sync, Chromium), Jinja2 (new), boto3 (new), moto (new, dev), ApexCharts 3.54.1, Leaflet 1.9.4, Work Sans (OFL).

**Spec:** `docs/superpowers/specs/2026-12-03-filtered-themed-reports-design.md`

## Global Constraints

- Work on branch `test_main` in the same repo (no worktrees). Commit messages carry **no** Co-Authored-By / "Generated with" lines. Never push.
- **Precondition:** the ApexCharts + Leaflet switch (uncommitted changes under `app/modules/dashboard/`, `tests/dashboard/`, `CLAUDE.md` at plan time) must be committed by the user first. If `git status` still shows them modified, stop and ask; never commit or revert them yourself.
- The user's `uvicorn --reload` server restarts on every `.py` edit and fails running jobs: say so before the first code edit.
- Run tests with `venv/bin/python -m pytest` from `platform/backend/` (the env is `venv/`, not `.venv/`).
- No migration. Reports stay recorded in `jobs.result`.
- No number or sentence the dashboard didn't compute; no model call anywhere in this feature.
- The printing browser loads only `https://report.invalid/…`; every other request is aborted. Fonts and chart libraries are vendored files, never a CDN.
- AWS keys only in `.env` / the server environment: never in code, docs, tests, `.env.example` or git.
- Settings names: `AWS_BUCKET` (empty = local folder), `AWS_DEFAULT_REGION` (default `ap-south-1`), `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` (unprefixed, like Laravel), `PLATFORM_REPORTS_S3_PREFIX` (default `nimbli-reports/`), `PLATFORM_REPORTS_LINK_SECONDS` (default 300).
- S3 key: `<prefix>state/<job_id>/<slug>.pdf`, `ContentType: application/pdf`. Local: `PLATFORM_REPORTS_DIR/state/<job_id>/<slug>.pdf`.
- Design keys: `radial_tiles`, `triangles`, `mosaic`, `blocks` (labels "Radial Tiles", "Triangles", "Mosaic", "Blocks"); default = the survey's last report job's design, else `blocks`.
- Every design: **coloured** front cover (template `02_FrontCover_Colour`), **white** back cover (`07_BackCover_White`). Client-logo / QR "Graphic Area" boxes are not copied.
- Sambodhi logo top-left on the front and back cover: **reversed** (black → white, red kept) on the dark covers radial_tiles / triangles / mosaic, original on blocks and on the white back cover. Source file: `app/modules/dashboard_report/templates/assets/sambodhi-logo.<svg|png>` supplied by the user; if missing when Task 3 starts, stop and ask for it.
- Up to 60 places per request; `survey_name` optional, ≤120 chars, fallback `"Survey <id>"`.
- One report browser at a time across jobs (process-wide lock).
- Install hint text, exact: `python -m playwright install --with-deps chromium`.
- `/dashboard-report/options` and `/dashboard-report/summary` stay unchanged.

## Review Focus

1. Place names with `&`, `'`, `<` ("Daman & Diu", "Jammu & Kashmir") must print as text, never break the HTML or the slug. Test: Task 4 `test_place_names_escaped`.
2. One place with no values for the chosen filters fails on its own; the others still print. Test: Task 6 `test_place_without_values_fails_alone`.
3. S3 refusing an upload (bad keys, no network) fails that place with "Could not store the PDF: …", the job finishes, no local copy kept. Test: Task 6 `test_upload_failure_fails_the_place_only`.
4. A chart that throws while drawing shows "This chart could not be drawn." and the PDF still prints (not a 60 s timeout). Test: Task 5 `test_broken_chart_still_prints`.
5. Report jobs made before this change (old `result` shape, no `stored`, string places) must still list, show status and download, not 500. Test: Task 7 `test_old_jobs_still_listed_and_downloadable`.

---

### Task 1: Theme filter narrows cards and indicator (Dashboard + report)

**Files:**
- Modify: `app/modules/dashboard/service.py` (`_State.__init__`, `_cards_and_headline`, new `validate`)
- Modify: `app/modules/dashboard/filters.py` (`options`: indicators by theme)
- Modify: `docs/dashboard-frontend-guide.md` §5 (filter bar) and §6 (view)
- Test: `tests/dashboard/test_theme.py`

**Interfaces:**
- Consumes: `meaning.Meaning.theme`, `figs.default_cards(figures)`, `figs.default_headline(figures, cards)`.
- Produces: `service.validate(db: Session, survey_id: int, flt: Filters) -> None` (raises `FilterError` / `SummaryError` exactly as `view` would for period, place, theme, indicator; computes no values). `_cards_and_headline(figures, config, meanings, theme) -> tuple[list[str], str | None]`.

In the test frame (`tests/dashboard/helpers.py`) themes are: KPI-01 Demography, KPI-03 Education, KPI-10 and `pct_inst_del_hmis` Maternal Health, the rest HMIS / Census.

- [ ] **Step 1: Write the failing tests** (`ctx` fixture as in `tests/dashboard/test_view.py`)

```python
def test_theme_narrows_cards_and_default_indicator(db, ctx):
    out = service.view(db, 1, Filters(theme="Maternal Health"), ["cards"])
    assert out["cards"] and {c["id"] for c in out["cards"]} <= {"KPI-10", "pct_inst_del_hmis"}
    assert out["filters"]["indicator"] in {"KPI-10", "pct_inst_del_hmis"}

def test_indicator_from_another_theme_is_refused(db, ctx):
    with pytest.raises(FilterError, match="is not in the Education theme"):
        service.view(db, 1, Filters(theme="Education", indicator="KPI-10"))

def test_unknown_theme_is_refused(db, ctx):
    with pytest.raises(FilterError, match="No figures in the Sports theme"):
        service.view(db, 1, Filters(theme="Sports"))

def test_no_theme_unchanged(db, ctx):
    out = service.view(db, 1, Filters(), ["cards"])
    assert out["filters"]["indicator"] == "KPI-10" and len(out["cards"]) > 2

def test_filters_list_only_the_themes_indicators(db, ctx):
    opts = service.filters(db, 1, Filters(theme="Education"))
    assert [i["id"] for i in opts["indicators"]] == ["KPI-03"]

def test_validate_checks_without_computing(db, ctx):
    service.validate(db, 1, Filters(state="Bihar"))
    with pytest.raises(FilterError):
        service.validate(db, 1, Filters(period="1999-2000|Nope"))
```

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/dashboard/test_theme.py -v`. Expected: FAIL (cards ignore theme, no `validate`).

- [ ] **Step 3: Implement.** Load meanings before cards in `_State.__init__`; `_cards_and_headline` with a theme keeps only that theme's figures: Configure / default cards inside it, else `figs.default_cards(themed)`; headline = config headline if in theme, else `figs.default_headline(themed, cards)`. Messages, exact: `f"No figures in the {theme} theme."`, `f"{label} is not in the {theme} theme."` (label = `meanings[id].label`). `validate` = construct `_State` and return. In `filters.options`, when `filters.theme` is set, `indicators` keeps only figures whose `themes[id] == filters.theme`.

- [ ] **Step 4: Run** `venv/bin/python -m pytest tests/dashboard -q`. Expected: all pass (existing dashboard tests unchanged).

- [ ] **Step 5: Update the guide** §5/§6: "Choosing a theme narrows the cards, the indicator list and the default indicator to that theme; an indicator from another theme is a 422."

- [ ] **Step 6: Commit**

```bash
git add app/modules/dashboard/service.py app/modules/dashboard/filters.py docs/dashboard-frontend-guide.md tests/dashboard/test_theme.py
git commit -m "feat(dashboard): theme filter narrows cards and indicator"
```

---

### Task 2: Report storage (S3 or local folder)

**Files:**
- Create: `app/modules/dashboard_report/storage.py`
- Modify: `app/core/config.py` (settings), `requirements.txt` (`boto3>=1.35,<2`), `requirements-dev.txt` (`moto[s3]>=5,<6`), `tests/conftest.py` (blank AWS env), `.env.example`
- Test: `tests/dashboard_report/test_storage.py` (+ `tests/dashboard_report/__init__.py`)

**Interfaces:**
- Produces (all in `storage.py`):
  - `class StorageError(RuntimeError)`
  - `configured() -> bool` (bucket set)
  - `key(job_id: str, slug: str) -> str`
  - `local_path(job_id: str, slug: str) -> Path`
  - `put(job_id: str, slug: str, data: bytes) -> str` returns `"s3"` or `"local"`; raises `StorageError("Could not store the PDF: <reason>")`.
  - `link(job_id: str, slug: str, *, download: bool = False) -> tuple[str, datetime]` presigned GET, `ResponseContentDisposition` `inline; filename="<slug>.pdf"` or `attachment; …`, `ResponseContentType` `application/pdf`; returns (url, expires_at UTC).
  - `read(job_id: str, slug: str, stored: str) -> bytes | None`.
- Settings (exact): `aws_bucket: str = Field("", validation_alias="AWS_BUCKET")`, `aws_region: str = Field("ap-south-1", validation_alias="AWS_DEFAULT_REGION")`, `aws_access_key_id: str | None = Field(None, validation_alias="AWS_ACCESS_KEY_ID")`, `aws_secret_access_key: str | None = Field(None, validation_alias="AWS_SECRET_ACCESS_KEY")`, `reports_s3_prefix: str = "nimbli-reports/"`, `reports_link_seconds: int = 300`. The keys are passed to `boto3.client("s3", …)` only when set (boto3 doesn't read `.env`), else boto3's own chain.

- [ ] **Step 1: Add to `tests/conftest.py`** before app imports: `os.environ["AWS_BUCKET"] = ""`, `os.environ["AWS_ACCESS_KEY_ID"] = "testing"`, `os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"` (no test may reach real S3). Install: `venv/bin/pip install -r requirements.txt -r requirements-dev.txt`.

- [ ] **Step 2: Write the failing tests** (fixture `s3` = `moto.mock_aws()` + bucket `test-bucket` in `ap-south-1` + monkeypatched `settings.aws_bucket`)

```python
def test_local_when_no_bucket(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "reports_dir", tmp_path)
    assert storage.put("j1", "bihar", b"%PDF-x") == "local"
    assert storage.local_path("j1", "bihar").read_bytes() == b"%PDF-x"
    assert storage.read("j1", "bihar", "local") == b"%PDF-x"

def test_put_on_s3_with_key_and_type(s3):
    assert storage.put("j1", "bihar-patna", b"%PDF-x") == "s3"
    obj = s3.get_object(Bucket="test-bucket", Key="nimbli-reports/state/j1/bihar-patna.pdf")
    assert obj["ContentType"] == "application/pdf" and obj["Body"].read() == b"%PDF-x"

def test_link_inline_or_attachment(s3):
    storage.put("j1", "bihar", b"%PDF-x")
    url, expires = storage.link("j1", "bihar")
    assert "inline" in unquote(url) and expires > datetime.now(timezone.utc)
    assert "attachment" in unquote(storage.link("j1", "bihar", download=True)[0])

def test_put_failure_raises_storage_error(monkeypatch):
    monkeypatch.setattr(settings, "aws_bucket", "no-such-bucket-here")
    with mock_aws(), pytest.raises(StorageError, match="Could not store the PDF"):
        storage.put("j1", "bihar", b"%PDF-x")
```

- [ ] **Step 3: Run** `venv/bin/python -m pytest tests/dashboard_report/test_storage.py -v`. Expected: FAIL (no module).

- [ ] **Step 4: Implement `storage.py`** with a lazily built client (built per call or cached by (region, key id); tests patch settings between calls, so don't cache across settings changes). Wrap `botocore` errors into `StorageError`.

- [ ] **Step 5: Run** the tests. Expected: PASS.

- [ ] **Step 6: `.env.example`**: add `AWS_BUCKET=`, `AWS_DEFAULT_REGION=ap-south-1`, `AWS_ACCESS_KEY_ID=`, `AWS_SECRET_ACCESS_KEY=`, `PLATFORM_REPORTS_S3_PREFIX=nimbli-reports/`, `PLATFORM_REPORTS_LINK_SECONDS=300` with a one-line comment "empty bucket = PDFs kept in PLATFORM_REPORTS_DIR".

- [ ] **Step 7: Commit**

```bash
git add app/modules/dashboard_report/storage.py app/core/config.py requirements.txt requirements-dev.txt tests/conftest.py .env.example tests/dashboard_report/
git commit -m "feat(reports): store report PDFs on S3, or the local folder without a bucket"
```

---

### Task 3: Designs and vendored assets

**Files:**
- Create: `app/modules/dashboard_report/designs.py`
- Create: `app/modules/dashboard_report/templates/designs/<key>/tokens.css`, `cover.svg`, `back.svg` for the four keys
- Create: `app/modules/dashboard_report/templates/assets/` → `apexcharts.min.js` (3.54.1), `leaflet.js` + `leaflet.css` (1.9.4), `WorkSans-300.woff2`, `-400`, `-500`, `-600`, `-700`, `OFL.txt`, `sambodhi-logo.<svg|png>` (user's file), `sambodhi-logo-reversed.<svg|png>` (derived: SVG = swap the black fills to `#FFFFFF`; PNG = Pillow, every dark pixel to white keeping alpha, red untouched)
- Test: `tests/dashboard_report/test_designs.py`

**Interfaces:**
- Produces: `@dataclass(frozen=True) class Design: key: str; label: str; swatches: tuple[str, str, str, str]; palette: tuple[str, ...]; logo: str` (series colours for `Apex.colors`; `logo` = `"reversed"` for radial_tiles / triangles / mosaic, `"normal"` for blocks); `DESIGNS: dict[str, Design]`; `DEFAULT = "blocks"`; `public() -> list[dict]` → `[{"key", "label", "colours": [4 swatches]}]` in the order radial_tiles, triangles, mosaic, blocks; `TEMPLATES_DIR`, `ASSETS_DIR: Path`; `asset_names() -> set[str]`.

Source material: `Sambodhi_Summary_Report_HTML/Option1_RadialTiles` (radial_tiles), `Option2_Triangles`, `Option3_Mosaic`, `Option4_Blocks`. From each, `pages/02_FrontCover_Colour.html` → `cover.svg` (the `<svg>` art and the background colour; drop logo boxes), `pages/07_BackCover_White.html` → `back.svg`, and the colour tokens (`--ink` #1B2A2E, `--muted` #55676B, `--rule` #C9D6D2, primary/accent/card colours, top-bar colours) into `tokens.css` as CSS custom properties only. Swatches = the four most-used brand colours of each option (e.g. blocks: `#26327D #A53334 #69BDD7 #F2C9D9`).

Download assets once from npm (`https://cdn.jsdelivr.net/npm/apexcharts@3.54.1/dist/apexcharts.min.js`, `leaflet@1.9.4/dist/leaflet.js|css`, `@fontsource/work-sans` woff2 latin files + its OFL licence) into a fresh empty folder in the scratchpad, check sizes and that the JS files start with their licence banner, then copy into `assets/`.

- [ ] **Step 1: Write the failing tests**

```python
def test_four_designs_in_order():
    assert [d["key"] for d in designs.public()] == ["radial_tiles", "triangles", "mosaic", "blocks"]
    assert all(len(d["colours"]) == 4 for d in designs.public()) and designs.DEFAULT == "blocks"

def test_each_design_has_tokens_and_art():
    for key in designs.DESIGNS:
        folder = designs.TEMPLATES_DIR / "designs" / key
        assert (folder / "tokens.css").read_text().count("--") >= 6
        for art in ("cover.svg", "back.svg"):
            assert (folder / art).read_text().lstrip().startswith("<svg")

def test_logo_variant_per_cover():
    assert {k: d.logo for k, d in designs.DESIGNS.items()} == {
        "radial_tiles": "reversed", "triangles": "reversed", "mosaic": "reversed", "blocks": "normal"}
    names = designs.asset_names()
    assert any(n.startswith("sambodhi-logo.") for n in names)
    assert any(n.startswith("sambodhi-logo-reversed.") for n in names)

def test_assets_vendored_and_no_remote_fonts():
    assert {"apexcharts.min.js", "leaflet.js", "leaflet.css", "WorkSans-400.woff2"} <= designs.asset_names()
    for p in (designs.TEMPLATES_DIR / "designs").rglob("*"):
        if p.is_file():
            assert "fonts.googleapis" not in p.read_text(errors="ignore")
```

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/dashboard_report/test_designs.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `designs.py` and add the files.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add app/modules/dashboard_report/designs.py app/modules/dashboard_report/templates tests/dashboard_report/test_designs.py
git commit -m "feat(reports): four Sambodhi report designs and vendored chart libraries and font"
```

---

### Task 4: Report HTML (Jinja2 templates + drawing script)

**Files:**
- Create: `app/modules/dashboard_report/render.py`
- Create: `app/modules/dashboard_report/templates/report.html`, `templates/base.css`, `templates/report.js`
- Modify: `requirements.txt` (`jinja2>=3.1,<4`)
- Test: `tests/dashboard_report/test_render.py`

**Interfaces:**
- Consumes: `designs.DESIGNS`, `dashboard.service.map_geojson(name) -> dict`, a `view()` answer (shape: `tests/dashboard/test_view.py::test_view_shape_and_json_safe`; findings carry `sentence` and `panel`; panels carry `renderer` ∈ apexcharts/leaflet/table with `option` / `map` / `rows`, plus `title`, `height`).
- Produces: `render.html(view: dict, *, design: str, survey_name: str, maps: dict[str, dict]) -> str`; `render.maps_for(view: dict) -> dict[str, dict]` (every name in `view["meta"]["maps"]` → `map_geojson(name)`); `render.BASE = "https://report.invalid/"`. Assets referenced as `assets/<name>` relative to `BASE`.

Page content and order are spec "HTML templates" §1–6. Choices fixed here:
- Jinja2 `Environment(autoescape=True)`, `FileSystemLoader(designs.TEMPLATES_DIR)`; the view, maps and design palette go into `<script id="report-data" type="application/json">{{ payload | tojson }}</script>`; `report.js` reads it.
- Covers are fixed A4 sheets in a named page `cover` (no margin boxes, margin 0). Inner pages flow with `@page { size: A4; margin: … }` and CSS page margin boxes: `@bottom-left { content: "<place> · <period> | Summary Report" }`, `@bottom-right { content: "page " counter(page) " of " counter(pages) }` (Chrome ≥131). Top colour bar: builder's call (a `position: fixed` element repeats on every printed page in Chrome).
- `report.js` follows `docs/dashboard-frontend-guide.md` §7.1/§8 (`apexOptions` helpers: labels, label colours, axes on; tooltips off; no click events), plus: `chart.animations.enabled = false`, `chart.toolbar.show = false`, `window.Apex = {chart: {fontFamily: "Work Sans", foreColor: <--ink>}, colors: <design palette>}`; Leaflet `L.map(el, {zoomControl: false, attributionControl: true, …})` with the inlined GeoJSON, no tiles; table panels are plain HTML rows (Place · Value · Change · Rank · Flags, `thead` repeats across pages). Each draw in `try`; on error the box text becomes exactly "This chart could not be drawn." When every panel has rendered (ApexCharts `render()` promises resolved, Leaflet `fitBounds` done), set `window.reportReady = true` and `window.reportErrors = <count>`.
- Empty parts are left out: no findings → no Key Findings page; no explore panels → no Evidence page.

- [ ] **Step 1: Write the failing tests** (build a view with the `ctx` fixture from `tests/dashboard/test_view.py`: `v = service.view(db, 1, Filters(state="Bihar"))`)

```python
def test_cards_findings_notes_in_document(db, ctx):
    v = service.view(db, 1, Filters(state="Bihar"))
    out = render.html(v, design="blocks", survey_name="Maternal health review", maps=render.maps_for(v))
    data = _payload(out)          # parse the report-data JSON back
    assert data["view"]["cards"] == v["cards"]
    for c in v["cards"]:
        assert html.escape(c["label"]) in out
    for f in v["findings"]:
        assert html.escape(f["sentence"]) in out
    assert "Maternal health review" in out and "Key Findings" in out and "Evidence in Brief" in out

def test_place_names_escaped(db, ctx):
    v = service.view(db, 1, Filters(state="Bihar"))
    v["scope"]["name"] = "Daman & Diu <x>"
    out = render.html(v, design="triangles", survey_name="A & B", maps={})
    assert "Daman &amp; Diu &lt;x&gt;" in out and "<x>" not in out.split("report-data")[0]

def test_no_outside_addresses(db, ctx):
    v = service.view(db, 1, Filters())
    out = render.html(v, design="mosaic", survey_name="S", maps=render.maps_for(v))
    assert not [u for u in re.findall(r"https?://[^\s\"')]+", out) if not u.startswith(render.BASE)]

def test_each_design_uses_its_tokens(db, ctx):
    v = service.view(db, 1, Filters())
    for key in designs.DESIGNS:
        assert f"designs/{key}/tokens.css" in render.html(v, design=key, survey_name="S", maps={})

def test_no_findings_no_key_findings_page(db, ctx):
    v = service.view(db, 1, Filters()); v["findings"] = []
    assert "Key Findings" not in render.html(v, design="blocks", survey_name="S", maps={})
```

(Tokens may be linked as `assets`-style URLs under `BASE` or inlined; if inlined, assert on a token value instead. Keep the assertion meaningful.)

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/dashboard_report/test_render.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `render.py`, `report.html`, `base.css`, `report.js`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add app/modules/dashboard_report/render.py app/modules/dashboard_report/templates requirements.txt tests/dashboard_report/test_render.py
git commit -m "feat(reports): report HTML from the dashboard view, per design"
```

---

### Task 5: Printing with headless Chrome

**Files:**
- Create: `app/modules/dashboard_report/printer.py`
- Test: `tests/dashboard_report/test_printer.py`

**Interfaces:**
- Consumes: `render.BASE`, `designs.ASSETS_DIR`, `designs.TEMPLATES_DIR` (for `designs/<key>/*` files), `settings.scrape_browser_enabled`, `settings.scrape_browser_sandbox`.
- Produces:
  - `class BrowserUnavailable(RuntimeError)` with message `"Reports need the headless browser (Chromium). Install it with: python -m playwright install --with-deps chromium"`.
  - `class PrintError(RuntimeError)`.
  - `class Printer` — context manager. `__init__(self, on_wait: Callable[[str], None] | None = None)`; `__enter__` takes the module lock `_LOCK` (calling `on_wait("Waiting for another report to finish printing")` if it has to wait), raises `BrowserUnavailable` when browser mode is off or Chromium can't launch; `pdf(self, html: str, timeout_s: float = 60) -> bytes`; `blocked: list[str]` (aborted URLs, for tests); `__exit__` closes browser and releases the lock.
  - `page_count(data: bytes) -> int` (count `/Type /Page` objects, not `/Pages`).

Choices fixed here: Playwright sync API; `chromium.launch(headless=True, chromium_sandbox=settings.scrape_browser_sandbox)`; one browser per `with`, a new page per `pdf()`; `page.route("**/*", handler)`: `BASE` → the html, `BASE + "assets/<name>"` → file from `ASSETS_DIR` (name must be in `asset_names()`), `BASE + "designs/<key>/<file>"` → from `TEMPLATES_DIR/designs` (key in `DESIGNS`), anything else → `route.abort()` and append to `blocked`. `page.goto(BASE)`, `page.wait_for_function("window.reportReady === true", timeout=timeout_s*1000)`; timeout → `PrintError("Charts did not finish drawing")`; then `page.pdf(format="A4", print_background=True, prefer_css_page_size=True)`.

- [ ] **Step 1: Write the failing tests** (mark `@pytest.mark.browser`, use the `browser_ok` fixture from `tests/conftest.py`; build `v` and `out` as in Task 4)

```python
@pytest.mark.browser
def test_prints_a_real_pdf_offline(db, ctx, browser_ok):
    v = service.view(db, 1, Filters(state="Bihar"))
    with printer.Printer() as p:
        data = p.pdf(render.html(v, design="blocks", survey_name="S", maps=render.maps_for(v)))
        assert p.blocked == []
    assert data.startswith(b"%PDF") and printer.page_count(data) >= 4

@pytest.mark.browser
def test_outside_request_is_blocked(browser_ok):
    page = '<html><body><img src="https://example.com/x.png"><script>window.reportReady=true</script></body></html>'
    with printer.Printer() as p:
        p.pdf(page)
        assert any("example.com" in u for u in p.blocked)

@pytest.mark.browser
def test_broken_chart_still_prints(db, ctx, browser_ok):
    v = service.view(db, 1, Filters(state="Bihar"))
    panel = next(p for p in v["sections"]["explore"] if p["renderer"] == "apexcharts")
    panel["option"] = {"chart": {"type": "no-such-chart"}, "series": "broken"}
    t0 = time.monotonic()
    with printer.Printer() as p:
        data = p.pdf(render.html(v, design="blocks", survey_name="S", maps=render.maps_for(v)))
    assert data.startswith(b"%PDF") and time.monotonic() - t0 < 30

def test_browser_off_is_unavailable(monkeypatch):
    monkeypatch.setattr(settings, "scrape_browser_enabled", False)
    with pytest.raises(printer.BrowserUnavailable, match="playwright install --with-deps chromium"):
        with printer.Printer():
            pass

def test_page_count():
    assert printer.page_count(b"<< /Type /Pages >> << /Type /Page >> << /Type /Page>>") == 2
```

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/dashboard_report/test_printer.py -v`. Expected: FAIL (no module). Browser tests run here (Chromium 1148/1248 is installed locally); if they skip, say so.
- [ ] **Step 3: Implement** `printer.py`.
- [ ] **Step 4: Run** the tests. Expected: PASS (5 passed). Open one produced PDF (write it to the scratchpad) and look at pages 1–3 to check the cover, cards and a chart actually render; fix layout before committing.
- [ ] **Step 5: Commit**

```bash
git add app/modules/dashboard_report/printer.py tests/dashboard_report/test_printer.py
git commit -m "feat(reports): print report HTML to PDF in an offline headless Chrome"
```

---

### Task 6: The report job (themed, with the simple fallback)

**Files:**
- Create: `app/modules/dashboard_report/reports.py` (new home of `run_job`, `history`, `files_public`; imports `dashboard.service` at module level — keep it out of `dashboard_report/service.py`, which `dashboard/context.py` imports, to avoid a circular import)
- Modify: `app/modules/dashboard_report/service.py` (remove `run_job`, `pdf_path`, `zip_bytes`, `job_dir`; keep `load_context`, `options`, `summary`, `slug`)
- Modify: `app/modules/dashboard_report/pdf.py` (`render(summary: dict, notice: str | None = None) -> bytes`: notice printed as the first line of page 1)
- Modify: `app/modules/jobs/service.py:429-440` (import `run_job` from `dashboard_report.reports`)
- Test: `tests/dashboard_report/test_report_job.py`

**Interfaces:**
- Consumes: `dashboard.service.view`, `dashboard.service.validate` (Task 1), `dashboard.context.get_context`, `render.html` / `render.maps_for` (Task 4), `printer.Printer` / `BrowserUnavailable` / `PrintError` / `page_count` (Task 5), `storage.put` / `StorageError` (Task 2), `designs.DESIGNS` (Task 3), `dashboard_report.summary.build`, `pdf.render`.
- Produces:
  - `run_job(db: Session, job: Job, payload: dict, update: Callable[..., None]) -> None` — payload = the Task 7 request body as a dict.
  - `place_label(state: str, district: str | None) -> str` → `"All India"`, `"Bihar"`, `"Patna, Bihar"`.
  - `expand_places(ctx, payload: dict) -> list[dict]` → `[{"state": str | None, "district": str | None, "label": str}]`, deduplicated, All India first when asked, then the request order, `all_states` adds `scope.data_states(ctx)` sorted.
  - `history(db: Session, survey_id: int, limit: int = 20) -> list[dict]`, scanning the newest 200 `state_reports` jobs and keeping those whose `result.request.survey_id` (or the job's payload) equals `survey_id`.
  - `last_design(db: Session, survey_id: int) -> str` (from `history`, else `designs.DEFAULT`).
  - `files_public(job: Job) -> list[dict]` — each file entry plus `url` (`/dashboard-report/reports/{job_id}/files/{slug}.pdf` when succeeded), and when `stored == "s3"`: `presigned_url`, `expires_at` (ISO UTC) from `storage.link`; else both `None`. Entries without `stored` count as `"local"`.
  - File entry keys: `place` (label), `state`, `district`, `slug`, `status`, `error`, `layout` (`"themed"` | `"simple"`), `pages`, `bytes`, `period`, `design`, `stored`.

Behaviour: survey name on the cover = `payload["survey_name"]` or `f"Survey {survey_id}"`; design = `payload["design"]` (the router has filled the default). `update(progress=f"{i}/{n} · {label}")` per place; `update(result={"request": payload, "files": files})` after each place; final status/progress/error as today (`"Done: {ok} of {n} report(s)"`). Enter `Printer(on_wait=lambda m: update(progress=m))` once; on `BrowserUnavailable`, set progress `"Report browser unavailable: simple layout. Install it with: python -m playwright install --with-deps chromium"` and use the fallback: state / All India → `pdf.render(summary.build(old_ctx, filters.period, state_or_None, None, None), notice="Simple layout: the report browser is not available on this server")` with `old_ctx = dashboard_report.service.load_context(db, sid)`, `layout="simple"`; district → that place fails with the `BrowserUnavailable` message. Slug = `service.slug(label)` (`"patna-bihar"`), duplicates get `-x`. A `StorageError` / `FilterError` / `PrintError` / any exception fails only that place (`error` = message, ≤500 chars).

- [ ] **Step 1: Write the failing tests.** Use `tests/dashboard/helpers.py` frames with `get_context` monkeypatched in both `dashboard.service` and `dashboard_report.reports`; a `FakePrinter` (context manager whose `pdf(html)` records the html and returns `b"%PDF-1.7 fake /Type /Page"`); a fake `update` collecting calls; `reports_dir` → `tmp_path`.

```python
def test_one_pdf_per_place_with_labels_and_slugs(...):
    run_job(db, job, {"survey_id": 1, "filters": {}, "places": [{"state": "All India"}, {"state": "Bihar"},
            {"state": "Bihar", "district": "Patna"}], "design": "blocks", "survey_name": "S"}, update)
    files = last_result(update)["files"]
    assert [(f["place"], f["slug"], f["status"], f["layout"]) for f in files] == [
        ("All India", "all-india", "succeeded", "themed"), ("Bihar", "bihar", "succeeded", "themed"),
        ("Patna, Bihar", "patna-bihar", "succeeded", "themed")]
    assert all(f["stored"] == "local" and f["design"] == "blocks" for f in files)

def test_all_states_adds_every_state(...):   # 6 states in the frame, All India first when listed
def test_place_without_values_fails_alone(...):  # filters period with no values for Goa only -> Goa failed, rest succeeded
def test_upload_failure_fails_the_place_only(...):  # storage.put raises StorageError for "bihar" -> error starts "Could not store the PDF", others succeeded, no local file for bihar
def test_no_browser_simple_layout_for_states_district_fails(...):  # FakePrinter.__enter__ raises BrowserUnavailable
    # Bihar -> succeeded, layout "simple", PDF starts with %PDF (real reportlab); Patna -> failed, error mentions "playwright install"
def test_theme_and_indicator_reach_the_view(...):  # filters {"theme": "Maternal Health"} -> the recorded html's report-data has view.filters.theme == "Maternal Health"
def test_history_newest_first_for_the_survey(db):  # 3 Job rows (2 for survey 7, 1 for survey 8) -> history(db, 7) ids newest first; last_design == the newest one's design
```

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/dashboard_report/test_report_job.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `reports.py`, the `pdf.render` notice, the `jobs/service.py` import.
- [ ] **Step 4: Run** `venv/bin/python -m pytest tests/dashboard_report tests/test_dashboard_report.py -q`. Expected: new tests pass; `test_endpoints_options_summary_and_report_job` may now fail on the old request body — that is fixed in Task 7, note it and move on.
- [ ] **Step 5: Commit**

```bash
git add app/modules/dashboard_report/reports.py app/modules/dashboard_report/service.py app/modules/dashboard_report/pdf.py app/modules/jobs/service.py tests/dashboard_report/test_report_job.py
git commit -m "feat(reports): report job prints each place from the dashboard view and stores it"
```

---

### Task 7: Endpoints, history, downloads and docs

**Files:**
- Modify: `app/modules/dashboard_report/router.py`
- Modify: `tests/test_dashboard_report.py` (endpoint tests to the new body)
- Modify: `CLAUDE.md` ("State reports and dashboard overview" section), `docs/dashboard-frontend-guide.md` (new "Reports" section)
- Test: `tests/dashboard_report/test_report_api.py`

**Interfaces:**
- Consumes: `reports.history`, `reports.last_design`, `reports.files_public`, `storage.link` / `storage.read` / `storage.local_path`, `designs.public` / `DESIGNS`, `dashboard.service.validate`, `dashboard.context.get_context`.
- Produces (HTTP):
  - `POST /dashboard-report/reports` body:
    ```python
    class ReportPlace(BaseModel): state: str; district: str | None = None
    class ReportFilters(BaseModel): period: str | None = None; level: str | None = None; theme: str | None = None; indicator: str | None = None
    class ReportsRequest(BaseModel):
        survey_id: int
        filters: ReportFilters = ReportFilters()
        places: list[ReportPlace] = Field(default_factory=list, max_length=60)
        all_states: bool = False
        design: str | None = None
        survey_name: str | None = Field(default=None, max_length=120)
    ```
    → 202 `{job_id, status, design}`. 404 no merged data. 422: no places and not `all_states` ("Choose at least one place, or all states."); unknown design (`"Unknown design 'x'; choose radial_tiles, triangles, mosaic or blocks."`); `validate()` FilterError on the first place (period / indicator / theme / unknown state). The payload stored on the job has `design` filled with the default when omitted.
  - `GET /dashboard-report/reports?survey_id=&limit=20` (1–50) → `{"reports": [{job_id, status, progress, created_at, design, filters, survey_name, files, zip_url}]}`. Declared before `/reports/{job_id}`.
  - `GET /dashboard-report/reports/{job_id}` → as today, files from `files_public`.
  - `GET /dashboard-report/reports/{job_id}/files/{name}.pdf[?download=true]`: file must be a succeeded entry of the job; `stored == "s3"` → `RedirectResponse(storage.link(...)[0], status_code=302)`; else `FileResponse` inline/attachment as today. 404 otherwise.
  - `GET /dashboard-report/reports/{job_id}/all.zip`: `storage.read` per succeeded file.
  - `GET /dashboard-report/designs` → `designs.public()`.

- [ ] **Step 1: Write the failing tests** (`TestClient(app)`; jobs run for real with the browser off in tests → simple layout for states; reuse the Website-only survey helpers `new_survey`, `web`, `merged` from `tests/test_dashboard_report.py`)

```python
def test_reports_job_end_to_end_local(db):       # POST {"places":[{"state":"All India"}], "all_states": true} -> 202, poll -> succeeded, files All India + Bihar, layout "simple", GET url -> %PDF, zip -> PK
def test_validation_422s(db):                    # no places; design "neon"; filters.period "1999-2000|X"; old body {"places": ["Bihar"]}
def test_default_design_is_last_used(db):        # first POST design "mosaic"; second POST without design -> response design "mosaic"
def test_history_lists_survey_reports_newest_first(db)
def test_s3_file_redirects_to_presigned_link(db, monkeypatch):
    # insert a succeeded Job with result files [{"slug":"bihar","status":"succeeded","stored":"s3",...}],
    # monkeypatch storage.link -> ("https://bucket.s3.amazonaws.com/x?sig", datetime)
    r = client.get(f"/dashboard-report/reports/{job.id}/files/bihar.pdf", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("https://bucket.s3")
    s = client.get(f"/dashboard-report/reports/{job.id}").json()["files"][0]
    assert s["presigned_url"].startswith("https://bucket.s3") and s["expires_at"]
def test_old_jobs_still_listed_and_downloadable(db, tmp_path, monkeypatch):
    # a Job row shaped like before this change: payload {"survey_id": s, "period": None, "places": ["Bihar"]},
    # result {"request": {...same...}, "files": [{"place": "Bihar", "slug": "bihar", "status": "succeeded", "error": None}]}
    # and the PDF at storage.local_path(job.id, "bihar") -> history lists it (design None), status 200, file 200 %PDF
def test_designs_endpoint():                     # 4 entries, keys in order
```

- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/dashboard_report/test_report_api.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the router changes; update `tests/test_dashboard_report.py::test_endpoints_options_summary_and_report_job` and `test_endpoints_refuse_unmerged_survey_and_empty_places` to the new body (same assertions on files, URLs, zip).
- [ ] **Step 4: Run** `venv/bin/python -m pytest -q`. Expected: whole suite passes (browser tests pass or skip; report the counts).
- [ ] **Step 5: Docs.** `CLAUDE.md` "State reports" section: request body (filters, places, design, survey_name), Chrome printing offline + one browser at a time + simple fallback, designs, storage settings (names only), endpoints incl. history and the 302, "remove the fallback once Chromium runs on the server". Frontend guide: a "Reports" section — Generate request, poll `GET /reports/{id}`, View list `GET /reports?survey_id=`, Download = open `url` (or `presigned_url` before `expires_at`) with `target="_blank"`; a proxy must pass the 302 to the browser; Share is the portal's: share `url`, never a presigned URL; theme filter now narrows cards and indicator.
- [ ] **Step 6: Commit**

```bash
git add app/modules/dashboard_report/router.py tests/test_dashboard_report.py tests/dashboard_report/test_report_api.py CLAUDE.md docs/dashboard-frontend-guide.md
git commit -m "feat(reports): report endpoints take filters, places and a design; history and S3 downloads"
```

---

### Task 8: Test portal Report page (test_main only, its own commit)

**Files:**
- Modify: `app/static/ui/app.js` (Report page, around lines 1213–1500), `app/static/ui/index.html` if markup is there
- Test: `tests/test_local_ui.py` (existing; must still pass)

**Interfaces:**
- Consumes: `GET /dashboards/{id}/filters`, `GET /dashboard-report/designs`, `POST /dashboard-report/reports`, `GET /dashboard-report/reports?survey_id=`, `GET /dashboard-report/reports/{id}`.

Page: filter bar (period, level, theme, indicator from `/dashboards/{id}/filters`); places picker (All India, "All states", states, and after picking one state its districts); design picker showing each design's four swatches; survey name field (optional); Generate → progress line from polling; View list (newest first) with per file: place, period, design, layout badge ("simple" when fallback), **Download** (`<a href=url target="_blank" rel="noopener">`), **Share** disabled. Remove the old card/headline pickers and the `/summary` preview buttons on this page only (the Dashboard page keeps using `/summary`).

- [ ] **Step 1:** Implement the page.
- [ ] **Step 2: Run** `venv/bin/python -m pytest tests/test_local_ui.py -q`. Expected: PASS.
- [ ] **Step 3:** Manually: with the user's server running, open `/etl/ui`, Report page, survey 102, generate for one state with design Triangles; Download opens the PDF in a new tab. (Don't edit `.py` files while the user has jobs running.)
- [ ] **Step 4: Commit** (this commit must never be cherry-picked to deployment branches)

```bash
git add app/static/ui/
git commit -m "chore(ui): Report page with dashboard filters, designs and the reports list (test_main only)"
```
