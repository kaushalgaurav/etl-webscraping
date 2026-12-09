"""Dashboard overview and reports.

GET  /dashboard-report/options        what a survey can report on (periods, places, figures)
POST /dashboard-report/summary        cards, trend, per-place values, movers, insights (JSON)
GET  /dashboard-report/designs        the four report designs (for the picker), with preview pictures
GET  /dashboard-report/designs/{key}/{cover|page}.png   a preview picture (servers without S3)
POST /dashboard-report/reports        one PDF per place from the Dashboard's filters, background job (202)
GET  /dashboard-report/reports        a survey's reports, newest first (the View list)
GET  /dashboard-report/reports/{id}   job status and one entry per place
GET  /dashboard-report/reports/{id}/files/{slug}.pdf   opens the PDF (S3: 302 to a presigned link)
GET  /dashboard-report/reports/{id}/all.zip
GET  /dashboard-report/translations         stored report translations (to check / correct)
PATCH /dashboard-report/translations/{id}   a person's wording, used from the next report on
"""
import io
import zipfile
from inspect import cleandoc

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.api_docs import errors, example
from app.db.session import get_db
from app.models import Job
from app.modules.dashboard import service as dashboard
from app.modules.dashboard.scope import FilterError, Filters
from app.modules.dashboard_report import designs, languages, previews, reports, service, storage, translations
from app.modules.dashboard_report.summary import SummaryError
from app.modules.jobs import service as jobs
from app.modules.kpi.explorer import ExplorerError

router = APIRouter(prefix="/dashboard-report", tags=["dashboard-report"])
JOB_TYPE = "state_reports"

_FIGURE_FIELDS = """
**Figures** (`options.figures[]`, `summary.cards[]`, `summary.headline`) carry, besides `id`,
`label`, `group`, `unit`, `value`, `value_text`, `previous`, `change`, `verdict`:

| Field | Meaning | Show |
|---|---|---|
| `kind` | `count` or `rate` (set for Website figures too) | |
| `direction` | `up` = higher is better, `down` = lower is better, `neutral` | |
| `concept` | What the figure measures (indicator dictionary), or `null` | Not needed on screen |
| `period_type` | `running_total`, `current` or `rate` | Not needed on screen |
| `period_text` | `"total up to 02 Dec 2026"` / `"as published on 02 Dec 2026"` when the source gives no period of its own; `null` otherwise | Under the card value, small grey text |
| `derived` | `true` for a rate the backend built from two figures (e.g. maternal deaths ÷ deliveries × 1,000) | A small "calculated" tag; `headline.definition` says from what |

Derived-rate ids look like `rate_<formula>__<table id>` and are stable: safe to store as a chosen
card or headline. A running total with no period of its own (most live feeds) has `previous`,
`change` and `verdict` = `null`, no movers and no trend line: show "—", not 0.
"""

_FIGURE_EXAMPLE = {
    "id": "rate_maternal_deaths_per_1000_deliveries__90", "label": "Maternal deaths per 1,000 deliveries",
    "group": "Website", "unit": "per 1,000 deliveries", "kind": "rate", "direction": "down",
    "concept": "maternal_deaths_per_1000_deliveries", "period_type": "rate",
    "period_text": "total up to 02 Dec 2026", "derived": True, "value": 1.8567, "value_text": "1.86",
    "previous": None, "change": None, "verdict": None}


class SummaryRequest(BaseModel):
    survey_id: int
    period: str | None = Field(default=None, description=(
        "A period `key` from /options (send it back unchanged); default the latest full year."))
    place: str | None = Field(default=None, description="A state, or empty / 'All India' for the whole country.")
    cards: list[str] | None = Field(default=None, max_length=8, description="Figure ids; default nimbli's six.")
    headline: str | None = Field(default=None, description="The figure behind trend, bars, movers and table.")


class ReportPlace(BaseModel):
    state: str = Field(description="A state, or 'All India'.")
    district: str | None = Field(default=None, description="A district of that state.")


class ReportFilters(BaseModel):
    """The Dashboard's filters (GET /dashboards/{id}/filters) without the place."""
    period: str | None = None
    level: str | None = None
    theme: str | None = None
    indicator: str | None = None


class ReportsRequest(BaseModel):
    # Fields of the old body (period, cards, headline) are refused, not silently ignored.
    model_config = ConfigDict(extra="forbid")

    survey_id: int
    filters: ReportFilters = Field(default_factory=ReportFilters)
    places: list[ReportPlace] = Field(default_factory=list, max_length=60,
                                      description="One PDF each. `{\"state\": \"All India\"}` = the country.")
    all_states: bool = Field(default=False, description="Add every state of the survey.")
    design: str | None = Field(default=None, description=(
        "radial_tiles | triangles | mosaic | blocks; default = this survey's last report's design, else blocks."))
    survey_name: str | None = Field(default=None, max_length=120,
                                    description="Printed on the cover; default 'Survey <id>'.")
    language: str = Field(default="en", max_length=8, description=(
        "A `code` from `GET /dashboards/{id}/filters` → `languages`: `en` (default) or `hi`. "
        "Hindi is translated by Google Translate or Sarvam (every number checked) and needs "
        "GOOGLE_TRANSLATE_API_KEY or SARVAM_API_KEY on the server."))


class TranslationPatch(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


def _context(db: Session, survey_id: int):
    try:
        return service.load_context(db, survey_id)
    except SummaryError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


_REPORT_OPTIONS_DOC = """Periods, places and figures (with their default cards and headline).

    **Periods:** a Website-only survey whose sources give no period reads
    `"label": "Latest published (02 Dec 2026)"` (older snapshots: `"Published during 2025-2026"`);
    the `key` is still the financial year (`"2026-2027"`): send it back unchanged.
    """


@router.get("/options", summary="What a survey can report on",
            responses={**errors(e404="The survey has no merged data to report on.")},
            description=cleandoc(_REPORT_OPTIONS_DOC) + "\n" + _FIGURE_FIELDS)
def report_options(survey_id: int = Query(...), db: Session = Depends(get_db)) -> dict:
    return service.options(_context(db, survey_id))


_REPORT_SUMMARY_DOC = """Feeds both the Dashboard cards and the Report page.

    - **Unrecognised places:** `meta.unmatched` lists place names a source used that are not in
      the district list (left out of every number), sorted by name. A state's report lists only
      that state's names (and those whose state is unknown); All India lists all. Empty = all matched.
    - **Insights** (`kind`, `text`) are fixed sentences, no model writes them. Rates rank places
      and show the gap from the state; a count shows its share of the state and concentration.
      "Needs attention" and "vs national" appear only for rates.
    - **Map:** `heatmap.map`, one shaded map per indicator; `heatmap.off_map` = places without a
      2011 boundary.
    - **Default cards / headline:** with Website data only, derived rates come first and the
      headline is a rate with a direction.
    """


@router.post("/summary", summary="Cards, trend, map, movers and insights for one place",
             responses={200: example({"headline": _FIGURE_EXAMPLE, "cards": [_FIGURE_EXAMPLE],
                                      "insights": [{"kind": "…", "text": "…"}],
                                      "meta": {"unmatched": ["…"]}}, "OK (abridged)"),
                        **errors(e404="The survey has no merged data to report on.",
                                 e422="Unknown period, place or figure.")},
            description=cleandoc(_REPORT_SUMMARY_DOC) + "\n" + _FIGURE_FIELDS)
def report_summary(body: SummaryRequest, db: Session = Depends(get_db)) -> dict:
    ctx = _context(db, body.survey_id)
    try:
        return service.summary(ctx, body.period, body.place, body.cards, body.headline)
    except (SummaryError, ExplorerError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/designs", summary="The four report designs, with preview pictures",
            responses={200: example([{
                "key": "blocks", "label": "Blocks", "colours": ["#26327D", "#A53334", "#69BDD7", "#F2C9D9"],
                "previews": {"cover": "https://…s3…/nimbli-reports/designs/blocks/cover-1a2b3c4d.png?X-Amz-…",
                             "page": "https://…s3…/nimbli-reports/designs/blocks/page-5e6f7a8b.png?X-Amz-…"},
                "expires_at": "2026-12-09T06:10:00+00:00"}], "The picker's designs.")})
def report_designs(request: Request) -> list[dict]:
    """`colours` = four swatches. `previews.cover` / `previews.page` = pictures of the coloured
    cover and the first inside page: signed S3 links valid until `expires_at` (fetch the list
    again after that), or this server's own picture route when no bucket is set (`expires_at`
    null). A preview that isn't available is null: show the swatches instead."""
    pictures = previews.links(
        lambda key, which: str(request.url_for("design_preview", key=key, which=which)))
    return [{**d, **pictures[d["key"]]} for d in designs.public()]


@router.get("/designs/{key}/{which}.png", name="design_preview", summary="One design preview picture",
            response_class=FileResponse, responses={404: {"description": "No such design or picture."}})
def design_preview(key: str, which: str) -> FileResponse:
    """The picture itself, for servers without an S3 bucket (with one, `/designs` links to S3)."""
    path = designs.preview_path(key, which)
    if path is None:
        raise HTTPException(status_code=404, detail="No such design preview.")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


@router.post("/reports", status_code=202, summary="Make one PDF per place (background job)",
             responses={202: example({"job_id": "…", "status": "queued", "design": "blocks", "language": "en"},
                                     "Job started."),
                        **errors(e404="The survey has no merged data to report on.",
                                 e422="No place, unknown design or language, a language not set up on the "
                                      "server, or a filter the survey doesn't have.")})
def create_reports(body: ReportsRequest, db: Session = Depends(get_db)) -> dict:
    """Each place is printed from `POST /dashboards/{id}/view` with these filters, so the PDF
    matches the Dashboard. Poll `GET /dashboard-report/reports/{job_id}`."""
    if not body.places and not body.all_states:
        raise HTTPException(status_code=422, detail="Choose at least one place, or all states.")
    try:
        language = languages.check(body.language)
    except languages.LanguageError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if body.design is not None and body.design not in designs.DESIGNS:
        raise HTTPException(status_code=422, detail=(
            f"Unknown design {body.design!r}; choose radial_tiles, triangles, mosaic or blocks."))
    first = body.places[0] if body.places else None
    flt = Filters.from_dict({**body.filters.model_dump(),
                                       "state": first.state if first else None,
                                       "district": first.district if first else None})
    try:   # fail now, not in the background: nothing merged, unknown period / place / theme / indicator
        dashboard.validate(db, body.survey_id, flt)
    except SummaryError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (FilterError, ExplorerError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    payload = body.model_dump()
    payload["design"] = body.design or reports.last_design(db, body.survey_id)
    payload["language"] = language.code
    job = jobs.enqueue(db, JOB_TYPE, payload=payload)
    return {"job_id": job.id, "status": job.status, "design": payload["design"], "language": language.code}


@router.get("/reports", summary="A survey's reports, newest first")
def list_reports(survey_id: int = Query(...), limit: int = Query(20, ge=1, le=50),
                 db: Session = Depends(get_db)) -> dict:
    """The View list: each report job with its files (Download = open `url`, or `presigned_url`
    before `expires_at`)."""
    return {"reports": reports.history(db, survey_id, limit)}


def _job(db: Session, job_id: str) -> Job:
    job = db.get(Job, job_id)
    if job is None or job.job_type != JOB_TYPE:
        raise HTTPException(status_code=404, detail="Report job not found.")
    return job


@router.get("/reports/{job_id}", summary="Report job status and files",
            responses={200: example({
                "job_id": "…", "status": "succeeded", "progress": "…", "error": None, "request": {"…": "…"},
                "files": [{"place": "Patna, Bihar", "slug": "patna-bihar", "status": "succeeded", "error": None,
                           "layout": "themed", "stored": "s3", "design": "blocks", "pages": 9,
                           "url": "/dashboard-report/reports/…/files/patna-bihar.pdf",
                           "presigned_url": "https://…", "expires_at": "2026-12-03T10:05:00+00:00"}],
                "zip_url": "/dashboard-report/reports/…/all.zip"}), **errors(e404="Report job not found.")})
def report_status(job_id: str, db: Session = Depends(get_db)) -> dict:
    """One entry per place; `url` is set once that place's PDF is ready. `zip_url` once any is.
    `layout: simple` = printed without the report browser (old layout)."""
    job = _job(db, job_id)
    files = reports.files_public(job)
    return {"job_id": job.id, "status": job.status, "progress": job.progress, "error": job.error,
            "request": (job.result or {}).get("request"), "files": files,
            "zip_url": f"/dashboard-report/reports/{job.id}/all.zip" if any(f["url"] for f in files) else None}


def _file(job: Job, name: str) -> dict | None:
    return next((f for f in (job.result or {}).get("files") or []
                 if f.get("slug") == name and f.get("status") == "succeeded"), None)


@router.get("/reports/{job_id}/files/{name}.pdf", summary="Open one place's PDF",
            responses={200: {"description": "The PDF (`download=true` = as attachment).",
                             "content": {"application/pdf": {}}},
                       302: {"description": "Stored on S3: redirect to a short-lived presigned link."},
                       **errors(e404="No such report file.")})
def report_file(job_id: str, name: str, download: bool = False, db: Session = Depends(get_db)):
    job = _job(db, job_id)
    entry = _file(job, name)
    if entry is None:
        raise HTTPException(status_code=404, detail="No such report file.")
    if entry.get("stored") == "s3":
        return RedirectResponse(storage.link(job.id, name, download=download)[0], status_code=302)
    path = storage.local_path(job.id, name)
    if not path.exists():
        raise HTTPException(status_code=404, detail="No such report file.")
    disposition = "attachment" if download else "inline"
    return FileResponse(path, media_type="application/pdf", filename=f"{name}.pdf",
                        content_disposition_type=disposition)


@router.get("/reports/{job_id}/all.zip", summary="Every PDF of the job as one zip",
            responses={200: {"description": "The zip.", "content": {"application/zip": {}}},
                       **errors(e404="Report job not found.")})
def report_zip(job_id: str, db: Session = Depends(get_db)) -> Response:
    job = _job(db, job_id)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for f in (job.result or {}).get("files") or []:
            if f.get("status") != "succeeded":
                continue
            data = storage.read(job.id, f["slug"], f.get("stored") or "local")
            if data is not None:
                archive.writestr(f"{f['slug']}.pdf", data)
    return Response(buffer.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="reports_{job_id[:8]}.zip"'})


@router.get("/translations", summary="Stored report translations")
def list_translations(language: str = Query("hi"), kind: str | None = Query(None, pattern="^(sentence|label|place)$"),
                      q: str | None = Query(None, max_length=200), limit: int = Query(100, ge=1, le=500),
                      db: Session = Depends(get_db)) -> dict:
    """Every text a report was translated into (`origin`: `google`, `sarvam` or `person`), to check and
    correct. `q` searches the English and the translation."""
    return {"translations": translations.entries(db, language, kind, q, limit)}


@router.patch("/translations/{translation_id}", summary="Correct one stored translation",
              responses={**errors(e404="No such translation.",
                                  e422="Empty, or a number of the English text is missing or changed.")})
def correct_translation(translation_id: str, body: TranslationPatch, db: Session = Depends(get_db)) -> dict:
    """The new wording is used from the next report on and never replaced by the service
    (`origin` becomes `person`). Keep every number of the English text."""
    if not body.text.strip():
        raise HTTPException(status_code=422, detail="The translation is empty.")
    try:
        return translations.correct(db, translation_id, body.text)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
