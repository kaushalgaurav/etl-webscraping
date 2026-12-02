"""Loading a survey for reports, and the `state_reports` job that writes PDFs.

PDFs go to `PLATFORM_REPORTS_DIR/state/<job_id>/<slug>.pdf`; the job's result
lists them, so no table is needed.
"""
from __future__ import annotations

import io
from dataclasses import replace
import re
import zipfile
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Dataset
from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report import pdf, webinfo
from app.modules.web_warehouse import unmatched
from app.modules.dashboard_report.summary import Context, SummaryError, build
from app.modules.live_feeds import state_dashboard
from app.modules.merging import survey, web_join

INDIA = "All India"


def load_context(db: Session, survey_id: int) -> Context:
    try:
        df = fr.prepare(survey.load_dashboard(db, survey_id))
    except survey.SurveyMergeError:
        df = None
    state_df = state_dashboard.load(db, survey_id)
    if not state_df.empty:
        state_df = state_df.copy()
        state_df[fr.STATE] = state_df["state_name"].map(fr.canonical_state)
        state_df["year"] = state_df["year"].astype(str)
    if df is None and state_df.empty:
        raise SummaryError(f"Survey {survey_id} has no merged data yet. Merge it first (Merge Data).")
    columns = list(df.columns if df is not None else []) + list(state_df.columns)
    labels = web_join.column_labels(db, survey_id, columns)
    kinds = state_dashboard.column_kinds(db, survey_id)
    info = webinfo.web_info(db, survey_id, columns)
    figures = figs.catalog(df, state_df, labels, kinds, info)
    if df is not None:
        slices = relabel_undated(fr.slices(df), figures, has_main=fr.has_hmis(df))
        sources, dims = fr.sources(df), fr.dimensions(df)
        filled = set(df.columns[df.notna().any()])
    else:
        years = sorted(set(state_df["year"].dropna()), key=lambda y: (fr._year_start(y), y))
        slices = [fr.Slice(y, y, y, None, {"year": y}) for y in years]
        sources, dims, filled = [], {}, set()
    merged = (db.query(Dataset.created_at)
              .filter(Dataset.table_name == survey.DASHBOARD_TABLE, Dataset.survey_id == survey_id)
              .order_by(Dataset.created_at.desc()).first())
    merged_at = merged[0].strftime("%d %b %Y") if merged and merged[0] else None
    return Context(survey_id=survey_id, df=df, state_df=state_df, figures=figures, slices=slices,
                   sources=sources, dims=dims, merged_at=merged_at, filled=filled,
                   unmatched=unmatched.unmatched_places(db, survey_id))


def relabel_undated(slices: list[fr.Slice], figures: list[figs.Figure], *, has_main: bool) -> list[fr.Slice]:
    """A Website-only survey whose figures all come from sources without a period
    (live feeds read "as published") is labelled by when it was read, never as a
    financial year's value. Keys stay the same (callers store them)."""
    web = [f for f in figures if f.group == "Website" and not f.derived]
    if has_main or not web or not all(f.undated and f.period_text for f in web) or not slices:
        return slices
    day = max(_day(f.period_text) for f in web)
    latest = slices[-1]
    return ([replace(s, label=f"Published during {s.year or s.label}") for s in slices[:-1]]
            + [replace(latest, label=f"Latest published ({day.strftime('%d %b %Y')})")])


def _day(period_text: str):
    from datetime import datetime
    return datetime.strptime(" ".join(period_text.split()[-3:]), "%d %b %Y")


def options(ctx: Context) -> dict:
    cards = figs.default_cards(ctx.figures)
    default = fr.default_slice(ctx.slices)
    return {
        "survey_id": ctx.survey_id,
        "periods": [s.public() for s in reversed(ctx.slices)] or [fr.all_data_slice().public()],
        "default_period": default.key,
        "places": ctx.places(),
        "figures": [f.public() for f in ctx.figures],
        "default_cards": cards,
        "default_headline": figs.default_headline(ctx.figures, cards),
        "max_cards": figs.MAX_CARDS,
    }


def summary(ctx: Context, period: str | None, place: str | None, cards: list[str] | None,
            headline: str | None) -> dict:
    return build(ctx, period, None if place in (None, "", INDIA) else place, cards, headline)


def slug(name: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return text or "place"


def job_dir(job_id: str) -> Path:
    return Path(settings.reports_dir) / "state" / job_id


def run_job(db: Session, job, payload: dict, update) -> None:
    """Write one PDF per place. One place failing doesn't stop the others."""
    ctx = load_context(db, int(payload["survey_id"]))
    places = list(payload.get("places") or [])
    if payload.get("all_states"):
        places = [p for p in places if p == INDIA] + ctx.places()
    places = list(dict.fromkeys(places))
    if not places:
        raise SummaryError("No places chosen.")
    folder = job_dir(job.id)
    folder.mkdir(parents=True, exist_ok=True)
    files, used = [], set()
    for index, place in enumerate(places, start=1):
        update(progress=f"{index}/{len(places)} · {place}")
        name = slug(place)
        while name in used:
            name += "-x"
        used.add(name)
        entry = {"place": place, "slug": name, "status": "failed", "error": None}
        try:
            data = summary(ctx, payload.get("period"), place, payload.get("cards"), payload.get("headline"))
            (folder / f"{name}.pdf").write_bytes(pdf.render(data))
            entry.update(status="succeeded", period=data["period"]["label"],
                         insights=len(data["insights"]), bytes=(folder / f"{name}.pdf").stat().st_size)
        except Exception as exc:  # noqa: BLE001 - recorded per place
            entry["error"] = str(exc)[:500]
        files.append(entry)
        update(result={"request": payload, "files": files})
    ok = sum(1 for f in files if f["status"] == "succeeded")
    update(status="succeeded" if ok else "failed",
           progress=f"Done: {ok} of {len(files)} report(s)",
           error=None if ok else "No report could be built; see each place's error.")


def pdf_path(job, name: str) -> Path | None:
    """The file of one place, only if the job's own result lists it."""
    files = ((job.result or {}).get("files") or []) if job else []
    if not any(f["slug"] == name and f["status"] == "succeeded" for f in files):
        return None
    path = job_dir(job.id) / f"{name}.pdf"
    return path if path.exists() else None


def zip_bytes(job) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for f in (job.result or {}).get("files") or []:
            path = pdf_path(job, f["slug"])
            if path is not None:
                archive.write(path, f"{f['slug']}.pdf")
    return buffer.getvalue()
