"""Job `kpi_template_match`: after each merge (and on `POST /kpi/template/match`), match the
Sambodhi template indicators this survey doesn't cover by a recipe to the survey's figures:
rules first, then the assistant for what's left. Stored in dash_template_matches; a person's
rows are never touched. Never fails a merge; no key = rules only.
Spec: docs/superpowers/specs/2026-12-17-dynamic-kpis-design.md §5.4.
"""
from __future__ import annotations

import hashlib
import json
import logging

from sqlalchemy.orm import Session

from app.constants.kpi_catalog import load_catalog
from app.models import Job
from app.modules.dashboard import context as dashboard_context
from app.modules.dashboard import meaning
from app.modules.dashboard_report import webinfo
from app.modules.dashboard_report.summary import Context
from app.modules.jobs import service as jobs
from app.modules.kpi import template_match as tm
from app.modules.kpi import template_store as store

log = logging.getLogger(__name__)
JOB_TYPE = "kpi_template_match"


def _years(ctx: Context, column: str) -> set[str]:
    out: set[str] = set()
    for df in (ctx.df, ctx.state_df):
        if df is not None and column in df.columns and "year" in df.columns:
            out |= {str(y) for y in df.loc[df[column].notna(), "year"].dropna().unique()}
    return out


def candidates(ctx: Context, meanings: dict[str, meaning.Meaning],
               info: dict[str, webinfo.TableInfo]) -> list[tm.Candidate]:
    """Every figure of the survey (not a difference of two) as matching sees it."""
    out = []
    for f in ctx.figures:
        if f.difference or not f.columns:
            continue
        t = info.get(f.columns[0])
        context = " ".join(x for x in ((t.table_name, t.site, t.figure) if t else (f.group,)) if x)
        out.append(tm.Candidate(figure_id=f.id, key=meanings[f.id].key, label=meanings[f.id].label,
                                unit=f.unit, kind=meanings[f.id].kind, context=context,
                                years=_years(ctx, f.columns[0])))
    return out


def covered_by_recipe(entry: dict, filled: set[str]) -> bool:
    """A recipe (not a proxy) whose columns this survey's merge has."""
    columns = tm.recipe_columns(entry.get("formula"))
    return bool(columns) and entry.get("status") == "computed" and all(c in filled for c in columns)


def open_entries(ctx: Context) -> list[dict]:
    """Template indicators to match: no recipe, a proxy, or a recipe this survey can't run."""
    return [e for e in load_catalog() if not tm.is_identity(e) and not covered_by_recipe(e, ctx.filled)]


def _fingerprint(entries: list[dict], cands: list[tm.Candidate]) -> str:
    text = json.dumps([sorted(e["id"] for e in entries),
                       sorted((c.key, c.label, c.unit, c.context) for c in cands)])
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def fingerprint_of(db: Session, survey_id: int) -> str | None:
    """The fingerprint the survey's stored assistant matches were made under, if any."""
    for r in store.load(db, survey_id) or []:
        if r.how == "assistant" and r.fingerprint:
            return r.fingerprint
    return None


def _last_job_fingerprint(db: Session, survey_id: int) -> str | None:
    job = (db.query(Job).filter(Job.job_type == JOB_TYPE, Job.survey_id == survey_id,
                                Job.status == "succeeded")
           .order_by(Job.finished_at.desc()).first())
    return ((job.result or {}).get("fingerprint")) if job else None


def run(db: Session, survey_id: int, job_id: str | None = None,
        last_fingerprint: str | None = None) -> dict:
    """Match, store, and say what happened. Raises SummaryError when nothing is merged."""
    ctx = dashboard_context.get_context(db, survey_id)
    meanings = meaning.load(db, survey_id, ctx.figures)
    info = webinfo.table_info(db, survey_id, [c for f in ctx.figures for c in f.columns])
    cands = candidates(ctx, meanings, info)
    entries = open_entries(ctx)
    rule = tm.rule_matches(entries, cands)
    ruled = {m.indicator_id for m in rule}
    used = {m.figure_key for m in rule}
    left = [e for e in entries if e["id"] not in ruled]
    free = [c for c in cands if c.key not in used]
    fp = _fingerprint(left, free)
    stored = store.load(db, survey_id)
    previous = last_fingerprint or fingerprint_of(db, survey_id) or _last_job_fingerprint(db, survey_id)
    calls = 0
    if previous == fp:
        keys, open_ids = {c.key for c in free}, {e["id"] for e in left}
        assistant = [store.Match(r.indicator_id, r.figure_key, "assistant", r.evidence or "", r.year_note, fp)
                     for r in stored or [] if r.how == "assistant" and r.status == "active"
                     and r.figure_key in keys and r.indicator_id in open_ids]
    else:
        found = tm.assistant_matches(left, free)
        assistant, calls, complete = found if found is not None else ([], 0, False)
        if complete:
            for m in assistant:
                m.fingerprint = fp
        else:
            fp = None     # a failed or partial call: the next run asks again
    try:
        written = store.replace_auto(db, survey_id, rule + assistant)
    except store.TableMissing as exc:
        log.warning("kpi_template_match: %s", exc)
        written = 0
    person = sum(1 for r in store.load(db, survey_id) or [] if r.how == "person" and r.status == "active")
    return {"rule": len(rule), "assistant": len(assistant), "stored": written, "kept_person": person,
            "unmatched": len(left) - len(assistant), "ai_calls": calls, "fingerprint": fp}


def enqueue(db: Session, survey_id: int) -> None:
    """Queue a run for the survey unless one is already queued."""
    queued = db.query(Job).filter(Job.job_type == JOB_TYPE, Job.status == "queued").all()
    if any(((j.result or {}).get("request") or {}).get("survey_id") == survey_id for j in queued):
        return
    jobs.enqueue(db, JOB_TYPE, payload={"survey_id": survey_id})
