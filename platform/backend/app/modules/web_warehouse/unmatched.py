"""Places a Website source names that are not in the district list.

Tables find them at Clean (`match_summary.unmatched`); live feeds drop them while
reading (`match_summary.dropped`, kept here because clean only sees the rows that
matched). Both are reported so no district disappears silently.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.constants.district_crosswalk import _tables, is_summary_row
from app.models import WebTable

LIST_LIMIT = 50
_NOT_PLACES = {"", "na", "n/a", "nan", "none", "null", "-", "total", "grand total", "all", "overall",
               "others", "other", "unknown", "not available"}


def remember_dropped(table: WebTable, names: list[str]) -> None:
    """Keep the names a feed read dropped on the table (a new dict, so the JSON change is saved)."""
    table.match_summary = {**(table.match_summary or {}),
                           "dropped": sorted({str(n) for n in names})[:LIST_LIMIT]}


def carried(table: WebTable) -> dict:
    """What a rebuilt summary must keep from the last read: {"dropped": [...]} or {}."""
    dropped = list((table.match_summary or {}).get("dropped") or [])
    return {"dropped": dropped} if dropped else {}


def _is_place(name: str) -> bool:
    text = str(name).strip()
    return text.lower() not in _NOT_PLACES and not is_summary_row(text)


def _state_name(state_id) -> str | None:
    if state_id in (None, ""):
        return None
    return next((s["state"] for s in _tables()[1].values() if str(s["state_id"]) == str(state_id)), None)


def unmatched_places(db: Session, survey_id: int) -> list[dict]:
    """[{name, state}] the district list doesn't know. A state-level source's
    dropped names are not districts and are left out; `state` is the source's
    one state when it has one (a one-state feed), else None."""
    found: dict[tuple, dict] = {}
    rows = db.query(WebTable.match_summary, WebTable.level, WebTable.template).filter(
        WebTable.survey_id == survey_id)
    for summary, level, template in rows:
        if level == "state":
            continue
        summary = summary or {}
        state = _state_name((template or {}).get("state_id"))
        for name in list(summary.get("unmatched") or []) + list(summary.get("dropped") or []):
            if _is_place(name):
                entry = {"name": str(name).strip(), "state": state}
                found[(entry["name"], state)] = entry
    return sorted(found.values(), key=lambda e: (e["name"], e["state"] or ""))
