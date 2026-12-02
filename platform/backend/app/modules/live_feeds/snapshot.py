"""Write one refresh of a live feed into web_raw as a dated snapshot.

Every value becomes one web_raw row with its level (state | district), the
moment it was read (`as_of`) and the financial year containing that moment.
Snapshots are appended, never replaced: the latest per year is what the
dashboard shows, the rest is the trend.
"""
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import WebRaw, WebTable
from app.models.web_base import bulk_insert
from app.modules.live_feeds import detect
from app.modules.live_feeds.replay import FetchAll
from app.modules.live_feeds.states import census_states


@dataclass
class SnapshotResult:
    rows: int = 0            # places written
    values: int = 0          # web_raw rows written
    states_ok: list[str] = field(default_factory=list)
    states_failed: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)


def financial_year(moment: datetime) -> str:
    start = moment.year if moment.month >= 4 else moment.year - 1
    return f"{start}-{start + 1}"


def _names(table: WebTable, indicators: dict[str, str]) -> dict[str, str]:
    meta = table.indicator_meta
    if meta:
        return {f: m.get("name") or f for f, m in meta.items() if f in indicators}
    return {f: f for f in indicators}


def write(db: Session, table: WebTable, fetched: FetchAll, as_of: datetime, *,
          default_path: str | None = None) -> SnapshotResult:
    template_path = (table.template or {}).get("path") or "$"
    state_names = dict(census_states())
    result = SnapshotResult(states_failed=list(fetched.failed))
    start = (db.query(func.max(WebRaw.row_number))
             .filter(WebRaw.web_table_id == table.id).scalar() or 0) + 1
    rows: list[dict] = []
    year = financial_year(as_of)

    def add(feed_rows: detect.FeedRows, state_code: str | None):
        names = _names(table, feed_rows.indicators)
        result.dropped += feed_rows.dropped
        for r in feed_rows.rows:
            result.rows += 1
            state_text = (r["place_text"] if feed_rows.level == "state"
                          else state_names.get(str(state_code)))
            for field_name, shown in names.items():
                value = r["values"].get(field_name)
                rows.append({"survey_id": table.survey_id, "web_table_id": table.id,
                             "row_number": start + len(rows), "place_text": r["place_text"],
                             "state_text": state_text, "year_text": year,
                             "column_name": shown,
                             "value_text": None if value is None else repr(value),
                             "level": feed_rows.level, "as_of": as_of})

    if fetched.default is not None:
        # A one-state site's districts are read as that state's (template.state_id).
        own = (table.template or {}).get("state_id")
        add(detect.read_rows(fetched.default, default_path or template_path, state_id=own,
                             force="district" if own else None), own)
    for code, payload in fetched.by_state.items():
        feed_rows = detect.read_rows(payload, template_path, state_id=int(code), force="district")
        if feed_rows.level == "district":
            add(feed_rows, code)
            result.states_ok.append(code)
        else:
            result.states_failed.append(code)
    result.values = bulk_insert(db.connection(), WebRaw, rows) if rows else 0
    return result
