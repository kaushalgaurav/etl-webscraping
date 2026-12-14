"""Places an uploaded file names that are not in the district list."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import UploadTable
from app.modules.web_warehouse.unmatched import _is_place


def unmatched_places(db: Session, survey_id: int) -> list[dict]:
    """[{name, state}] the district list doesn't know from uploaded tables."""
    found: dict[tuple, dict] = {}
    rows = db.query(UploadTable.match_summary, UploadTable.state_name).filter(
        UploadTable.survey_id == survey_id)
    for summary, state_name in rows:
        summary = summary or {}
        state = state_name or None
        for name in list(summary.get("unmatched") or []) + list(summary.get("dropped") or []):
            if _is_place(name):
                entry = {"name": str(name).strip(), "state": state}
                found[(entry["name"], state)] = entry
    return sorted(found.values(), key=lambda e: (e["name"], e["state"] or ""))
