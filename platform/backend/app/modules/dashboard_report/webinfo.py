"""Where each merged Website or uploaded column came from: its table, site/file,
stored figure details and when it was last read. The figure catalog uses this to
classify figures, pair them into rates and word their period honestly."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable
from urllib.parse import urlparse

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import UploadMaster, UploadTable, WebMaster, WebTable
from app.modules.merging import figure_kinds
from app.modules.merging.figure_kinds import UPLOAD_KIND, WEB_KIND


@dataclass
class TableInfo:
    table_id: int
    table_name: str
    site: str              # host of the page (without "www."), or "upload:<file_name>"
    figure: str            # the stored figure (indicator) name
    kind: str | None       # stored kind (count | rate | unknown), if any
    admin_kind: bool       # the kind was set by a person (Rename), not guessed at Save
    undated: bool          # the source gives no period: a live feed or undated upload
    as_of: datetime | None  # latest moment the values were read
    source_kind: str = "web"


WebInfo = TableInfo

# An uploaded table's `site`: this prefix and the file's name.
UPLOAD_SITE = "upload:"


def uploaded_file(site: str | None) -> str | None:
    """The uploaded file a figure came from (its `site`), or None for any other source."""
    return site[len(UPLOAD_SITE):] if site and site.startswith(UPLOAD_SITE) else None


def site_of(url: str | None) -> str:
    host = (urlparse(url or "").hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _web_entries(db: Session, survey_id: int, wanted: set[str]) -> dict[str, TableInfo]:
    rows = (db.query(WebTable, WebMaster.indicator, func.max(WebMaster.as_of))
            .join(WebMaster, WebMaster.web_table_id == WebTable.id)
            .filter(WebTable.survey_id == survey_id)
            .group_by(WebTable.id, WebMaster.indicator).all())
    out: dict[str, TableInfo] = {}
    for table, indicator, as_of in rows:
        column = figure_kinds.merged_column(WEB_KIND, table.name, indicator)
        if column not in wanted:
            continue
        meta = next((m for m in (table.indicator_meta or {}).values()
                     if (m.get("name") or "") == indicator), {})
        out[column] = TableInfo(
            table_id=table.id, table_name=table.name, site=site_of(table.page_url),
            figure=indicator, kind=meta.get("kind"),
            admin_kind=meta.get("set_by") == "admin",
            undated=table.kind == "feed", as_of=as_of, source_kind="web")
    return out


def _upload_entries(db: Session, survey_id: int, wanted: set[str]) -> dict[str, TableInfo]:
    rows = (db.query(UploadTable, UploadMaster.indicator)
            .join(UploadMaster, UploadMaster.upload_table_id == UploadTable.id)
            .filter(UploadTable.survey_id == survey_id)
            .group_by(UploadTable.id, UploadMaster.indicator).all())
    out: dict[str, TableInfo] = {}
    for table, indicator in rows:
        column = figure_kinds.merged_column(UPLOAD_KIND, table.name, indicator)
        if column not in wanted:
            continue
        out[column] = TableInfo(
            table_id=table.id, table_name=table.name, site=f"{UPLOAD_SITE}{table.file_name}",
            figure=indicator, kind=None, admin_kind=False,
            undated=not (table.year or table.year_column), as_of=None, source_kind="upload")
    return out


def table_info(db: Session, survey_id: int, columns: Iterable[str]) -> dict[str, TableInfo]:
    wanted = set(columns)
    out = _web_entries(db, survey_id, wanted)
    out.update(_upload_entries(db, survey_id, wanted))
    return out


def web_info(db: Session, survey_id: int, columns: Iterable[str]) -> dict[str, TableInfo]:
    return _web_entries(db, survey_id, set(columns))
