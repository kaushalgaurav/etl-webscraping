"""What the /dashboards endpoints do."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.modules.dashboard import filters as filter_options
from app.modules.dashboard import meaning
from app.modules.dashboard.context import get_context
from app.modules.dashboard.scope import Filters


def filters(db: Session, survey_id: int, flt: Filters) -> dict:
    """Raises SummaryError (nothing merged) or FilterError (unknown filter)."""
    ctx = get_context(db, survey_id)
    themes = meaning.themes(meaning.load(db, survey_id, ctx.figures))
    return filter_options.options(ctx, flt, themes=themes)
