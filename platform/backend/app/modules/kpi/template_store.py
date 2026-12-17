"""Stored matches between Sambodhi template indicators and a survey's figures
(dash_template_matches). Runs of job `kpi_template_match` replace the `rule` / `assistant`
rows; a person's choice (`choose`) or rejection (`reject`) is never overwritten by a run.
Missing table (migration not applied): `load` gives None, writes raise TableMissing.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.models import DashTemplateMatch

log = logging.getLogger(__name__)
PERSON = "person"
AUTO = ("rule", "assistant")
_warned = False


class TableMissing(RuntimeError):
    pass


@dataclass
class Match:
    indicator_id: str
    figure_key: str
    how: str                 # rule | assistant
    evidence: str
    year_note: str | None = None
    fingerprint: str | None = None


def _missing(db: Session, exc: Exception) -> None:
    global _warned
    db.rollback()
    if not _warned:
        log.warning("dash_template_matches is missing (%s): template matches are off until the "
                    "migration is applied", exc.__class__.__name__)
        _warned = True


def load(db: Session, survey_id: int) -> list[DashTemplateMatch] | None:
    """Every stored row of the survey (active and rejected); None when the table is missing."""
    try:
        return (db.query(DashTemplateMatch).filter(DashTemplateMatch.survey_id == survey_id)
                .order_by(DashTemplateMatch.id).all())
    except (ProgrammingError, OperationalError) as exc:
        _missing(db, exc)
        return None


def _rows(db: Session, survey_id: int) -> list[DashTemplateMatch]:
    rows = load(db, survey_id)
    if rows is None:
        raise TableMissing("Template matches need the dash_template_matches migration.")
    return rows


def replace_auto(db: Session, survey_id: int, matches: list[Match]) -> int:
    """Replace the survey's rule / assistant rows with `matches`, leaving out indicators a
    person chose a figure for and pairs a person rejected. Returns how many were stored."""
    rows = _rows(db, survey_id)
    chosen = {r.indicator_id for r in rows if r.how == PERSON and r.status == "active"}
    taken = {(r.indicator_id, r.figure_key) for r in rows if r.how == PERSON}
    for r in rows:
        if r.how in AUTO:
            db.delete(r)
    db.flush()
    stored = 0
    for m in matches:
        if m.indicator_id in chosen or (m.indicator_id, m.figure_key) in taken:
            continue
        db.add(DashTemplateMatch(survey_id=survey_id, indicator_id=m.indicator_id,
                                 figure_key=m.figure_key, how=m.how, status="active",
                                 evidence=m.evidence, year_note=m.year_note,
                                 fingerprint=m.fingerprint))
        taken.add((m.indicator_id, m.figure_key))
        stored += 1
    db.commit()
    return stored


def _drop(db: Session, rows, indicator_id: str, figure_key: str | None = None, hows=None) -> None:
    for r in rows:
        if r.indicator_id == indicator_id and (figure_key is None or r.figure_key == figure_key) \
                and (hows is None or r.how in hows):
            db.delete(r)
    db.flush()


def choose(db: Session, survey_id: int, indicator_id: str, figure_key: str, user: str | None) -> None:
    """A person picks the figure for an indicator: replaces any match it had (rejections of
    other figures stay)."""
    rows = _rows(db, survey_id)
    _drop(db, [r for r in rows if r.status == "active" or r.figure_key == figure_key], indicator_id)
    db.add(DashTemplateMatch(survey_id=survey_id, indicator_id=indicator_id, figure_key=figure_key,
                             how=PERSON, status="active", evidence="chosen by a person",
                             updated_by=user))
    db.commit()


def reject(db: Session, survey_id: int, indicator_id: str, figure_key: str, user: str | None) -> None:
    """A person says "not this figure": the indicator loses that match and no run gives it back."""
    rows = _rows(db, survey_id)
    _drop(db, rows, indicator_id, figure_key)
    db.add(DashTemplateMatch(survey_id=survey_id, indicator_id=indicator_id, figure_key=figure_key,
                             how=PERSON, status="rejected", evidence="marked wrong by a person",
                             updated_by=user))
    db.commit()


def clear_person(db: Session, survey_id: int, indicator_id: str) -> None:
    """Forget a person's choice and rejections for an indicator: the next run decides again."""
    _drop(db, _rows(db, survey_id), indicator_id, hows=(PERSON,))
    db.commit()
