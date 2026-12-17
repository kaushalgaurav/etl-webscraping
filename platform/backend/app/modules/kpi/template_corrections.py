"""A person's corrections to template matches (`PATCH /kpi/template/matches`): pick a figure,
mark the current match wrong, or hand the indicator back to the automatic matching.
Stored by stable figure key, so a renamed Website / uploaded table keeps them."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.constants.kpi_catalog import load_catalog
from app.modules.dashboard import context as dashboard_context
from app.modules.dashboard import meaning
from app.modules.kpi import template_store as store
from app.modules.kpi import template_view

AUTO = "auto"


class NotFound(LookupError):
    pass


class NothingToReject(ValueError):
    pass


def correct(db: Session, survey_id: int, indicator_id: str, figure_id: str | None,
            user: str | None) -> dict:
    """Apply one correction and answer the indicator's row as `GET /kpi/template` gives it."""
    if indicator_id not in {e["id"] for e in load_catalog()}:
        raise NotFound(f"No template indicator {indicator_id!r}.")
    ctx = dashboard_context.get_context(db, survey_id)
    meanings = meaning.load(db, survey_id, ctx.figures)
    if figure_id == AUTO:
        store.clear_person(db, survey_id, indicator_id)
    elif figure_id is None:
        row = next((r for r in template_view.template(db, survey_id)["indicators"]
                    if r["id"] == indicator_id), None)
        current = (row or {}).get("match")
        if not current:
            raise NothingToReject("This indicator has no match to mark wrong.")
        store.reject(db, survey_id, indicator_id, meanings[current["figure_id"]].key, user)
    else:
        if figure_id not in meanings:
            raise NotFound(f"Figure {figure_id!r} isn't in this survey's merged data.")
        store.choose(db, survey_id, indicator_id, meanings[figure_id].key, user)
    return next(r for r in template_view.template(db, survey_id)["indicators"] if r["id"] == indicator_id)
