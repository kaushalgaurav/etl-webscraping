"""The survey's figures as the report sees them (kind, direction, period wording,
derived rates), so the assistant's answers agree with the report and dashboard."""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.modules.dashboard_report.figures import Figure


def survey_figures(db: Session, survey_id: int) -> dict[str, Figure]:
    from app.modules.dashboard_report.service import load_context
    from app.modules.dashboard_report.summary import SummaryError
    try:
        ctx = load_context(db, survey_id)
    except SummaryError:
        return {}
    except Exception:  # noqa: BLE001 - the assistant still answers, just without figure details
        logging.getLogger(__name__).exception("Survey %s figures could not be read", survey_id)
        return {}
    return {f.id: f for f in ctx.figures}
