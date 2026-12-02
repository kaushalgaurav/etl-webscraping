"""Where each merged Website column came from: its table, site, stored figure
details and when it was last read. The figure catalog uses this to classify
figures, pair them into rates and word their period honestly."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable
from urllib.parse import urlparse

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import WebMaster, WebTable
from app.modules.merging.web_join import merged_column


@dataclass
class WebInfo:
    table_id: int
    table_name: str
    site: str              # host of the page, without "www."
    figure: str            # the stored figure (indicator) name
    kind: str | None       # stored kind (count | rate | unknown), if any
    admin_kind: bool       # the kind was set by a person (Rename), not guessed at Save
    undated: bool          # the source gives no period: a live feed read "as published"
    as_of: datetime | None  # latest moment the values were read


def site_of(url: str | None) -> str:
    host = (urlparse(url or "").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def web_info(db: Session, survey_id: int, columns: Iterable[str]) -> dict[str, WebInfo]:
    wanted = set(columns)
    rows = (db.query(WebTable, WebMaster.indicator, func.max(WebMaster.as_of))
            .join(WebMaster, WebMaster.web_table_id == WebTable.id)
            .filter(WebTable.survey_id == survey_id)
            .group_by(WebTable.id, WebMaster.indicator).all())
    out: dict[str, WebInfo] = {}
    for table, indicator, as_of in rows:
        column = merged_column(table.name, indicator)
        if column not in wanted:
            continue
        meta = next((m for m in (table.indicator_meta or {}).values()
                     if (m.get("name") or "") == indicator), {})
        out[column] = WebInfo(table_id=table.id, table_name=table.name, site=site_of(table.page_url),
                              figure=indicator, kind=meta.get("kind"),
                              admin_kind=meta.get("set_by") == "admin",
                              undated=table.kind == "feed", as_of=as_of)
    return out
