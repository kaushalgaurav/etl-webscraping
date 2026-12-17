"""The `dashboard_prepare` job: after each merge, ask the assistant what the
figures the dictionary doesn't know mean (direction, theme, readable label,
kind) and store the guesses as `assistant` rows in dash_figure_meta.

The model only classifies names; it never sees or produces a value. A person's
correction or the dictionary always wins (meaning.resolve), and guesses are
never written over them. No key, a timeout or bad JSON leaves those figures
neutral ("default") and the run still succeeds. Each figure is asked about once:
its fingerprint (id, label, unit, table) is stored, so a re-run with the same
figures makes no new call.
"""
from __future__ import annotations

import hashlib
import logging
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.llm import client as llm
from app.llm.jsonreply import json_reply
from app.models import DashFigureMeta, DashPrepareRun, UploadTable, WebTable
from app.modules.dashboard import context, meaning
from app.modules.dashboard_report import service as report_service
from app.modules.dashboard_report.figures import Figure

log = logging.getLogger(__name__)

JOB_TYPE = "dashboard_prepare"
PURPOSE = "dashboard_meaning"
MAX_PER_CALL = 60
FIELDS = ("label", "direction", "theme", "kind")

SYSTEM = (
    "You classify the names of figures on a public-sector data dashboard (health, climate, "
    "education, any sector). For each figure you get its id, name, unit and source table. "
    "Say whether a higher value is better (up), worse (down) or neither (neutral); a short "
    "theme (2-4 words, e.g. 'Maternal health', 'Air quality'); a clearer label only when the "
    "name is a code or unreadable (else leave it out); and whether it is a count, a rate or a "
    "running total. You only classify names. Never write numbers or values. If unsure, leave "
    "a field out. Only use the ids you were given. Optionally list funnel orders: figure ids "
    "that are successive steps of one service path, largest first.")


class FigureGuess(BaseModel):
    id: str
    direction: Literal["up", "down", "neutral"] | None = None
    theme: str | None = Field(default=None, max_length=40)
    label: str | None = Field(default=None, max_length=60)
    kind: Literal["count", "rate", "running_total"] | None = None


class Guesses(BaseModel):
    figures: list[FigureGuess]
    steps: list[list[str]] = []


def fingerprint(figure: Figure, table_name: str | None) -> str:
    text = f"{figure.id}|{figure.label}|{figure.unit}|{table_name or ''}"
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def gaps(meanings: dict[str, meaning.Meaning]) -> list[str]:
    """Figure ids with any field that only has the figure's own default."""
    return [fid for fid, m in meanings.items() if any(m.how.get(f) == "default" for f in FIELDS)]


def _lines(figures: list[Figure], tables: dict[str, str]) -> str:
    return "\n".join(f"{f.id} | {f.label} | {f.unit or '-'} | {tables.get(f.id) or f.group}" for f in figures)


def _validated(raw: dict, wanted: set[str]) -> Guesses:
    """Keep only well-formed guesses for ids that were asked about."""
    keep = []
    for item in raw.get("figures") or []:
        try:
            guess = FigureGuess.model_validate(item)
        except Exception:  # noqa: BLE001 - one bad guess never spoils the rest
            continue
        if guess.id in wanted:
            keep.append(guess)
    steps = [s for s in (raw.get("steps") or []) if isinstance(s, list) and all(i in wanted for i in s)]
    return Guesses(figures=keep, steps=steps)


class _Loose(BaseModel):
    """The reply as sent; each guess is validated on its own afterwards."""
    figures: list[dict]
    steps: list = []


def suggest(figures: list[Figure], headings: list[str], tables: dict[str, str] | None = None) -> tuple[Guesses | None, int]:
    """(guesses, number of model calls). None when the model can't be used."""
    if not figures:
        return Guesses(figures=[]), 0
    client = llm.get_client()
    out, calls = Guesses(figures=[]), 0
    for start in range(0, len(figures), MAX_PER_CALL):
        chunk = figures[start:start + MAX_PER_CALL]
        user = "Figures (id | name | unit | source table):\n" + _lines(chunk, tables or {})
        if headings:
            user += "\n\nHeadings on the source pages:\n" + "\n".join(f"- {h}" for h in headings[:40])
        try:
            calls += 1
            reply = json_reply(client, [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                               _Loose, reasoning="low", purpose=PURPOSE, max_tokens=4000)
        except Exception as exc:  # noqa: BLE001 - no key, timeout, bad JSON: figures stay neutral
            log.warning("dashboard_prepare: the assistant could not classify figures: %s", exc)
            return None, calls
        got = _validated(reply.model_dump(), {f.id for f in chunk})
        out.figures.extend(got.figures)
        out.steps.extend(got.steps)
    return out, calls


def _web_tables(db: Session, survey_id: int, figures: list[Figure]) -> tuple[dict[str, str], list[str]]:
    """(figure id -> table name, page headings)."""
    from app.modules.dashboard_report import webinfo
    info = webinfo.table_info(db, survey_id, [c for f in figures for c in f.columns])
    tables = {f.id: info[f.columns[0]].table_name for f in figures if f.columns and f.columns[0] in info}
    names = sorted(
        {t.name for t in db.query(WebTable).filter(WebTable.survey_id == survey_id).all()}
        | {t.name for t in db.query(UploadTable).filter(UploadTable.survey_id == survey_id).all()}
    )
    return tables, names


def _stored_rows(db: Session, survey_id: int) -> dict[str, DashFigureMeta]:
    return {r.figure_key: r for r in db.query(DashFigureMeta).filter(DashFigureMeta.survey_id == survey_id)}


def run(db: Session, survey_id: int, job_id: str | None = None) -> dict:
    ctx = report_service.load_context(db, survey_id)
    meanings = meaning.load(db, survey_id, ctx.figures)
    tables, headings = _web_tables(db, survey_id, ctx.figures)
    by_id = ctx.by_id
    rows = _stored_rows(db, survey_id)
    missing = gaps(meanings)
    ask = []
    for fid in missing:
        if by_id[fid].added:
            continue      # an added KPI brings its own name, direction and theme
        row = rows.get(meanings[fid].key)
        if row is not None and row.fingerprint == fingerprint(by_id[fid], tables.get(fid)):
            continue      # asked before about this same figure
        ask.append(by_id[fid])
    guesses, calls = suggest(ask, headings, tables)
    # The model can take a while: re-read what is stored now, so a person's correction
    # saved meanwhile is seen (and never overwritten) and its row is not added twice.
    db.expire_all()
    rows = _stored_rows(db, survey_id)
    meanings = meaning.resolve(ctx.figures, meaning._stored_from(rows.values()), meaning.table_fields(db, survey_id))
    written = 0
    if guesses is not None:
        for g in guesses.figures:
            m = meanings[g.id]
            row = rows.get(m.key)
            if row is None:
                row = DashFigureMeta(survey_id=survey_id, figure_key=m.key)
                db.add(row)
                rows[m.key] = row
            row.fingerprint = fingerprint(by_id[g.id], tables.get(g.id))
            kind = "count" if g.kind == "running_total" else g.kind
            for name, value in (("label", g.label), ("direction", g.direction), ("theme", g.theme),
                                ("kind", kind)):
                if value and m.how.get(name) in ("default", "assistant"):
                    setattr(row, name, value)
                    setattr(row, f"{name}_how", "assistant")
            written += 1
        for steps in guesses.steps:
            if 3 <= len(steps) <= 6 and steps[0] in meanings:
                m = meanings[steps[0]]
                row = rows.get(m.key)
                if row is not None and not row.step_order and not m.steps:
                    row.step_order = list(steps)
        # Figures asked about with no guess back are remembered too (no new call next time).
        for f in ask:
            m = meanings[f.id]
            if m.key not in rows:
                row = DashFigureMeta(survey_id=survey_id, figure_key=m.key)
                db.add(row)
                rows[m.key] = row
            rows[m.key].fingerprint = fingerprint(f, tables.get(f.id))
    after = meaning.resolve(ctx.figures, meaning._stored_from(rows.values()), meaning.table_fields(db, survey_id))
    merged = context.latest_merge(db, survey_id)
    summary = {"figures": len(ctx.figures),
               "from_dictionary": sum(1 for m in after.values() if m.how.get("direction") == "dictionary"),
               "from_assistant": sum(1 for m in after.values() if m.how.get("direction") == "assistant"),
               "pending": len(gaps(after)), "ai_calls": calls, "asked": len(ask), "written": written}
    db.add(DashPrepareRun(survey_id=survey_id, job_id=job_id, merged_dataset_id=merged, status="succeeded",
                          profile=summary, figures=len(ctx.figures), ai_calls=calls))
    db.commit()
    context.invalidate(survey_id)
    return summary


def enqueue_after_merge(db: Session, survey_id: int | None) -> None:
    """Right after a merge: record the merged Website columns (meaning.record_web_fields)
    and queue a prepare run for the survey; never fails the caller. The run is skipped
    when one is already queued (not yet running) for the same survey."""
    if not survey_id:
        return
    try:
        meaning.record_table_fields(db, survey_id, context.latest_merge(db, survey_id))
    except (ProgrammingError, OperationalError) as exc:
        db.rollback()
        log.warning("dashboard column keys not recorded for survey %s: %s", survey_id, exc)
    except Exception:  # noqa: BLE001 - a merge never fails because of this
        db.rollback()
        log.exception("dashboard column keys not recorded for survey %s", survey_id)
    try:
        from app.modules.forecast import job as forecast_job
        forecast_job.enqueue(db, survey_id)
    except Exception:  # noqa: BLE001 - a merge never fails because of estimates
        db.rollback()
        log.exception("dashboard_forecast not queued for survey %s", survey_id)
    try:
        from app.modules.kpi import template_job
        template_job.enqueue(db, survey_id)
    except Exception:  # noqa: BLE001 - a merge never fails because of template matching
        db.rollback()
        log.exception("kpi_template_match not queued for survey %s", survey_id)
    try:
        from app.models import Job
        from app.modules.jobs import service as jobs
        queued = (db.query(Job).filter(Job.job_type == JOB_TYPE, Job.status == "queued").all())
        if any(((j.result or {}).get("request") or {}).get("survey_id") == survey_id for j in queued):
            return
        jobs.enqueue(db, JOB_TYPE, payload={"survey_id": survey_id})
    except (ProgrammingError, OperationalError) as exc:
        db.rollback()
        log.warning("dashboard_prepare not queued for survey %s: %s", survey_id, exc)
    except Exception:  # noqa: BLE001 - a merge never fails because of this
        db.rollback()
        log.exception("dashboard_prepare not queued for survey %s", survey_id)
