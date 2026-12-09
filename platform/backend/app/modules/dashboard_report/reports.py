"""The `state_reports` job: one PDF per place, made from the dashboard's own answer.

Per place: `dashboard.service.view` (the Dashboard's filters + that place) →
`render.html` in the chosen design → `printer.Printer` (offline headless
Chrome) → `storage.put` (S3, or the local folder). One place failing doesn't
stop the others. Without Chromium, states and All India fall back to the old
reportlab layout (`pdf.py`, marked "simple"); districts fail with the install
hint. The job's `result` = {request, files}: no table of its own.

Kept apart from `dashboard_report/service.py`, which `dashboard/context.py`
imports (this module imports the dashboard).
"""
from __future__ import annotations

from datetime import timezone
from typing import Callable

from sqlalchemy.orm import Session

from app.models import Job
from app.modules.dashboard import service as dashboard
from app.modules.dashboard.scope import INDIA, Filters, data_states
from app.modules.dashboard_report import (designs, languages, localize, pdf, printer, render, storage,
                                          translation)
from app.modules.dashboard_report.translations import Translator
from app.modules.dashboard_report.service import slug
from app.modules.dashboard_report.summary import build as build_summary

JOB_TYPE = "state_reports"
FILTER_KEYS = ("period", "level", "theme", "indicator")
SIMPLE_NOTICE = "Simple layout: the report browser is not available on this server"
HISTORY_SCAN = 200


def place_label(state: str | None, district: str | None) -> str:
    if not state or state == INDIA:
        return INDIA
    return f"{district}, {state}" if district else state


def expand_places(ctx, payload: dict) -> list[dict]:
    """The request's places, All India first when asked, then in request order;
    `all_states` adds every state of the survey. Duplicates dropped."""
    wanted: list[tuple[str | None, str | None]] = []
    for p in payload.get("places") or []:
        state = p.get("state") if isinstance(p, dict) else p
        district = p.get("district") if isinstance(p, dict) else None
        wanted.append((None, None) if state in (None, "", INDIA) else (state, district or None))
    if payload.get("all_states"):
        wanted += [(s, None) for s in sorted(data_states(ctx))]
    ordered = [w for w in wanted if w[0] is None] + [w for w in wanted if w[0] is not None]
    out, seen = [], set()
    for state, district in ordered:
        if (state, district) in seen:
            continue
        seen.add((state, district))
        out.append({"state": state, "district": district, "label": place_label(state, district)})
    return out


def _filters(payload: dict, place: dict) -> Filters:
    given = payload.get("filters") or {}
    return Filters.from_dict({**{k: given.get(k) for k in FILTER_KEYS},
                              "state": place["state"] or INDIA, "district": place["district"]})


def _simple_pdf(ctx, payload: dict, place: dict, language: languages.Language) -> bytes:
    if language.code != languages.ENGLISH:
        raise printer.BrowserUnavailable(f"reports in {language.english_name} are only printed by the report browser")
    if place["district"]:
        raise printer.BrowserUnavailable()
    period = (payload.get("filters") or {}).get("period")
    return pdf.render(build_summary(ctx, period, place["state"], None, None), notice=SIMPLE_NOTICE)


def run_job(db: Session, job: Job, payload: dict, update: Callable[..., None]) -> None:
    survey_id = int(payload["survey_id"])
    ctx = dashboard.get_context(db, survey_id)
    places = expand_places(ctx, payload)
    if not places:
        raise ValueError("No places chosen.")
    design = payload.get("design") or designs.DEFAULT
    survey_name = payload.get("survey_name") or f"Survey {survey_id}"
    language = languages.check(payload.get("language"))
    suffix = "" if language.code == languages.ENGLISH else f"-{language.code}"
    translator: Translator | None = None
    translation_down: str | None = None   # once Sarvam fails for good, the other places fail at once
    files: list[dict] = []
    used: set[str] = set()

    chrome = printer.Printer(on_wait=lambda message: update(progress=message))
    try:
        chrome.__enter__()
    except printer.BrowserUnavailable:
        chrome = None
        update(progress=f"Report browser unavailable: simple layout. Install it with: {printer.INSTALL}")
    try:
        for index, place in enumerate(places, start=1):
            update(progress=f"{index}/{len(places)} · {place['label']}")
            name = slug(place["label"]) + suffix
            while name in used:
                name += "-x"
            used.add(name)
            entry = {"place": place["label"], "state": place["state"], "district": place["district"],
                     "slug": name, "status": "failed", "error": None, "design": design,
                     "language": language.code,
                     "layout": "themed" if chrome else "simple"}
            try:
                if chrome is not None:
                    view = dashboard.view(db, survey_id, _filters(payload, place),
                                          list(dashboard.SECTIONS) + ["insights"])
                    maps = render.maps_for(view)
                    if language.code != languages.ENGLISH:
                        if translation_down:
                            raise translation.TranslationError(translation_down)
                        if translator is None:   # one per job: a text is asked (or failed) once
                            translator = Translator(db, language, translation.get_client())
                        translator.new_report()
                        try:
                            view = localize.view(view, translator)
                        except translation.TranslationError as exc:
                            translation_down = str(exc)
                            raise
                        entry["kept_english"] = view["meta"].get("kept_english", 0)
                    data = chrome.pdf(render.html(view, design=design, survey_name=survey_name,
                                                  maps=maps, language=language.code))
                    period = view["period"]["label"]
                else:
                    data = _simple_pdf(ctx, payload, place, language)
                    period = None
                stored = storage.put(job.id, name, data)
                entry.update(status="succeeded", stored=stored, bytes=len(data),
                             pages=printer.page_count(data), period=period)
            except Exception as exc:  # noqa: BLE001 - recorded per place
                db.rollback()   # a failed query must not poison the session for the next place
                entry["error"] = str(exc)[:500]
            files.append(entry)
            update(result={"request": payload, "files": files})
    finally:
        if chrome is not None:
            chrome.__exit__(None, None, None)
    ok = sum(1 for f in files if f["status"] == "succeeded")
    update(status="succeeded" if ok else "failed", progress=f"Done: {ok} of {len(files)} report(s)",
           error=None if ok else "No report could be built; see each place's error.")


# --- reading jobs back -------------------------------------------------------------

def _request(job: Job) -> dict:
    return (job.result or {}).get("request") or {}


def history(db: Session, survey_id: int, limit: int = 20) -> list[dict]:
    """The survey's report jobs, newest first (scans the newest HISTORY_SCAN report jobs)."""
    out = []
    for job in _survey_jobs(db, survey_id):
        req = _request(job)
        created = job.created_at.replace(tzinfo=job.created_at.tzinfo or timezone.utc) if job.created_at else None
        files = files_public(job)
        out.append({"job_id": job.id, "status": job.status, "progress": job.progress, "error": job.error,
                    "created_at": created.isoformat() if created else None,
                    "design": req.get("design"), "filters": req.get("filters"),
                    "language": req.get("language") or languages.ENGLISH,
                    "survey_name": req.get("survey_name"), "files": files,
                    "zip_url": f"/dashboard-report/reports/{job.id}/all.zip" if any(f["url"] for f in files) else None})
        if len(out) >= limit:
            break
    return out


def _survey_jobs(db: Session, survey_id: int):
    jobs = (db.query(Job).filter(Job.job_type == JOB_TYPE)
            .order_by(Job.created_at.desc()).limit(HISTORY_SCAN).all())
    return [j for j in jobs if str(_request(j).get("survey_id")) == str(survey_id)]


def last_design(db: Session, survey_id: int) -> str:
    """Read from the requests only: no file links are made for this."""
    for job in _survey_jobs(db, survey_id):
        if _request(job).get("design") in designs.DESIGNS:
            return _request(job)["design"]
    return designs.DEFAULT


def files_public(job: Job) -> list[dict]:
    """Each file entry with its stable `url` and, on S3, a fresh presigned link."""
    out = []
    for f in (job.result or {}).get("files") or []:
        ok = f.get("status") == "succeeded"
        stored = f.get("stored") or "local"
        entry = {**f, "stored": stored if ok else f.get("stored"),
                 "url": f"/dashboard-report/reports/{job.id}/files/{f['slug']}.pdf" if ok else None,
                 "presigned_url": None, "expires_at": None}
        if ok and stored == "s3":
            try:
                url, expires = storage.link(job.id, f["slug"])
                entry.update(presigned_url=url, expires_at=expires.isoformat())
            except Exception:  # noqa: BLE001 - the stable url still works
                pass
        out.append(entry)
    return out
