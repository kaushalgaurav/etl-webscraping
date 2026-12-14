"""Single source of truth for figures from user-provided tables (Website and uploaded files).

Model-free: no SQLAlchemy or database imports, so any layer (merging, KPI, dashboard,
reports, Nima) can ask which kind a column or figure group belongs to without circular imports.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re

from app.helpers.dataframe import snake_case

MAX_NAME = 63  # Postgres identifier limit


@dataclass(frozen=True)
class TableKind:
    key: str
    prefix: str
    group: str
    key_kind: str
    view_table: str
    state_name: str
    district_name: str
    state_id: str
    district_id: str

    @property
    def place_columns(self) -> tuple[str, ...]:
        return (self.state_name, self.district_name, self.state_id, self.district_id)


WEB_KIND = TableKind(
    "web", "web_", "Website", "web", "web",
    "web_state_name", "web_district_name", "web_state_id", "web_district_id",
)
UPLOAD_KIND = TableKind(
    "upload", "upload_", "Uploaded file", "upload", "uploads",
    "upload_state_name", "upload_district_name", "upload_state_id", "upload_district_id",
)
KINDS: tuple[TableKind, ...] = (WEB_KIND, UPLOAD_KIND)

PLACE_COLUMNS: frozenset[str] = frozenset(c for k in KINDS for c in k.place_columns)
STATE_NAME_COLUMNS: tuple[str, ...] = tuple(k.state_name for k in KINDS)
DISTRICT_NAME_COLUMNS: tuple[str, ...] = tuple(k.district_name for k in KINDS)


def kind_of(column: str) -> TableKind | None:
    """Return the TableKind whose prefix matches `column`, or None."""
    for kind in KINDS:
        if column.startswith(kind.prefix):
            return kind
    return None


def is_place_column(column: str) -> bool:
    return column in PLACE_COLUMNS


def is_table_figure(column: str) -> bool:
    """True when `column` is a figure from a Website or uploaded table (not a place column)."""
    return kind_of(column) is not None and not is_place_column(column)


def kind_of_group(group: str | None) -> TableKind | None:
    if not group:
        return None
    for kind in KINDS:
        if kind.group == group:
            return kind
    return None


def is_table_group(group: str | None) -> bool:
    return kind_of_group(group) is not None


def slug(name: str) -> str:
    """snake_case of the table name; a name with no Latin letters gets a stable hash."""
    if not re.search(r"[A-Za-z0-9]", name):
        return "t" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
    return snake_case(name)


def table_column(kind: TableKind, table_name: str, indicator: str) -> str:
    """`<prefix><table>_<indicator>`, cut to 63 characters with a hash keeping it unique."""
    full = f"{kind.prefix}{slug(table_name)}_{indicator}"
    if len(full) <= MAX_NAME:
        return full
    return f"{full[:56]}_{hashlib.sha1(full.encode('utf-8')).hexdigest()[:6]}"


def merged_column(kind: TableKind, table_name: str, indicator: str) -> str:
    """The column a figure gets in the merged tables (dashboard_master, dashboard_state)."""
    return snake_case(table_column(kind, table_name, indicator))
