"""Dashboard overview and state reports.

GET  /dashboard-report/options        what a survey can report on (periods, places, figures)
POST /dashboard-report/summary        cards, trend, per-place values, movers, insights (JSON)
POST /dashboard-report/reports        one PDF per place, as a background job (202)
GET  /dashboard-report/reports/{id}   job status and one entry per place
GET  /dashboard-report/reports/{id}/files/{slug}.pdf
GET  /dashboard-report/reports/{id}/all.zip
"""
from inspect import cleandoc

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.api_docs import errors, example
from app.db.session import get_db
from app.models import Job
from app.modules.dashboard_report import service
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


class ReportsRequest(BaseModel):
    survey_id: int
    period: str | None = None
    places: list[str] = Field(default_factory=list, max_length=60,
                              description="States, and/or 'All India'. One PDF each.")
    all_states: bool = Field(default=False, description="Add every state of the survey.")
    cards: list[str] | None = Field(default=None, max_length=8, description="Figure ids; default nimbli's six.")
    headline: str | None = Field(default=None, description="The figure behind trend, bars, movers and table.")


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


@router.post("/reports", status_code=202, summary="Make one PDF per place (background job)",
             responses={202: example({"job_id": "…", "status": "queued"}, "Job started."),
                        **errors(e404="The survey has no merged data to report on.",
                                 e422="Choose at least one place, or all states.")})
def create_reports(body: ReportsRequest, db: Session = Depends(get_db)) -> dict:
    """Poll `GET /dashboard-report/reports/{job_id}` for each place's PDF."""
    if not body.places and not body.all_states:
        raise HTTPException(status_code=422, detail="Choose at least one place, or all states.")
    _context(db, body.survey_id)  # fail now, not in the background, when there's no data
    job = jobs.enqueue(db, JOB_TYPE, payload=body.model_dump())
    return {"job_id": job.id, "status": job.status}


def _job(db: Session, job_id: str) -> Job:
    job = db.get(Job, job_id)
    if job is None or job.job_type != JOB_TYPE:
        raise HTTPException(status_code=404, detail="Report job not found.")
    return job


@router.get("/reports/{job_id}", summary="Report job status and files",
            responses={200: example({
                "job_id": "…", "status": "succeeded", "progress": "…", "error": None, "request": {"…": "…"},
                "files": [{"place": "Bihar", "slug": "bihar", "status": "succeeded", "error": None,
                           "url": "/dashboard-report/reports/…/files/bihar.pdf"}],
                "zip_url": "/dashboard-report/reports/…/all.zip"}), **errors(e404="Report job not found.")})
def report_status(job_id: str, db: Session = Depends(get_db)) -> dict:
    """One entry per place; `url` is set once that place's PDF is ready. `zip_url` once any is."""
    job = _job(db, job_id)
    files = [{**f, "url": f"/dashboard-report/reports/{job.id}/files/{f['slug']}.pdf"
              if f["status"] == "succeeded" else None}
             for f in (job.result or {}).get("files") or []]
    return {"job_id": job.id, "status": job.status, "progress": job.progress, "error": job.error,
            "request": (job.result or {}).get("request"), "files": files,
            "zip_url": f"/dashboard-report/reports/{job.id}/all.zip" if any(f["url"] for f in files) else None}


@router.get("/reports/{job_id}/files/{name}.pdf", summary="One place's PDF",
            responses={200: {"description": "The PDF (`download=true` = as attachment).",
                             "content": {"application/pdf": {}}},
                       **errors(e404="No such report file.")})
def report_file(job_id: str, name: str, download: bool = False, db: Session = Depends(get_db)):
    path = service.pdf_path(_job(db, job_id), name)
    if path is None:
        raise HTTPException(status_code=404, detail="No such report file.")
    disposition = "attachment" if download else "inline"
    return FileResponse(path, media_type="application/pdf", filename=f"{name}.pdf",
                        content_disposition_type=disposition)


@router.get("/reports/{job_id}/all.zip", summary="Every PDF of the job as one zip",
            responses={200: {"description": "The zip.", "content": {"application/zip": {}}},
                       **errors(e404="Report job not found.")})
def report_zip(job_id: str, db: Session = Depends(get_db)) -> Response:
    data = service.zip_bytes(_job(db, job_id))
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="reports_{job_id[:8]}.zip"'})
