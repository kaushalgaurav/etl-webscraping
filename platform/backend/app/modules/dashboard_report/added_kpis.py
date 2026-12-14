"""KPIs an admin added from a suggestion, as Dashboard figures.

Each is numerator ÷ denominator × scale over two figures the survey merged
(`dash_kpis`, status "added"; made by kpi/suggestions.py). Its parts are found by
stable key first (a Website figure's "web:<table external id>:<field>", through the
same lookup Configure's settings use), then by the column stored when it was added,
so a renamed Website table keeps its added KPIs after the next merge. An added KPI
whose parts are no longer in the merged data is left out (the KPIs page says why).
Spec: docs/superpowers/specs/2026-12-09-kpi-suggestions-design.md §5.5
"""
from __future__ import annotations

import logging

from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.models import DashKpi
from app.modules.dashboard_report.figures import Figure, group_of
from app.modules.merging import figure_kinds

log = logging.getLogger(__name__)
PREFIX = "kpi_"
_warned = False


def figure_id(row: DashKpi) -> str:
    return f"{PREFIX}{row.external_id.hex}"


def formula_words(numerator: str, denominator: str, scale: int) -> str:
    text = f"{numerator} ÷ {denominator}"
    return text if int(scale) == 1 else f"{text} × {int(scale):,}"


def added_rows(db: Session, survey_id: int) -> list[DashKpi] | None:
    """The survey's added KPIs, oldest first; None when the table is missing (migration)."""
    global _warned
    try:
        return (db.query(DashKpi)
                .filter(DashKpi.survey_id == survey_id, DashKpi.status == "added")
                .order_by(DashKpi.added_at, DashKpi.id).all())
    except (ProgrammingError, OperationalError):
        db.rollback()
        if not _warned:
            log.warning("dash_kpis is missing: added KPIs are off until the migration is applied")
            _warned = True
        return None


def version(db: Session, survey_id: int) -> tuple:
    """Changes whenever a KPI is added or removed (part of the Dashboard's cache key)."""
    rows = added_rows(db, survey_id) or []
    return tuple(sorted(r.external_id.hex for r in rows))


def column_of(key: str, stored: str, web_fields: dict[str, str]) -> str:
    """The merged column a part now lives in: its stable key's column, else the stored one."""
    if any(key.startswith(f"{k.key_kind}:") for k in figure_kinds.KINDS):
        for column, found in web_fields.items():
            if found == key or (key.startswith("web:") and found == key[len("web:"):]):
                return column
    return stored


def resolve(row: DashKpi, web_fields: dict[str, str]) -> tuple[str, str]:
    return (column_of(row.numerator_key, row.numerator, web_fields),
            column_of(row.denominator_key, row.denominator, web_fields))


def build_figure(fid: str, *, name: str, numerator: str, denominator: str, scale: int, unit: str,
                 direction: str, theme: str | None, numerator_label: str, denominator_label: str,
                 parts: dict[str, Figure] | None = None, added: bool = True) -> Figure:
    """A ratio figure the Dashboard computes with its own code (ratio_of_sums)."""
    num = (parts or {}).get(numerator)
    group = group_of(numerator)
    note = f"{formula_words(numerator_label, denominator_label, scale)}." + (
        " Added from a suggestion." if added else "")
    return Figure(
        id=fid, label=name, group=group, unit=unit, kind="rate", direction=direction,
        spec={"id": fid, "aggregation": "ratio_of_sums", "numerator": numerator,
              "denominator": denominator, "scale": scale},
        columns=[numerator, denominator], domain=theme or group, note=note,
        period_type="rate", period_text=num.period_text if num else None,
        undated=num.undated if num else False, table_id=num.table_id if num else None,
        site=num.site if num else None, added=added)


def missing_reason(row: DashKpi, columns: tuple[str, str], filled: set[str]) -> str | None:
    gone = [label for label, column in zip((row.numerator_label, row.denominator_label), columns)
            if column not in filled]
    if not gone:
        return None
    return (f"{' and '.join(gone)} {'is' if len(gone) == 1 else 'are'} no longer in this survey's "
            "merged data; it comes back when a merge has it again.")


def figures(db: Session, survey_id: int, catalogue: list[Figure], filled: set[str]) -> list[Figure]:
    """Added KPIs whose two parts the survey still has, as figures."""
    rows = added_rows(db, survey_id)
    if not rows:
        return []
    from app.modules.dashboard.meaning import table_fields   # avoids an import cycle

    fields = table_fields(db, survey_id)
    parts = {f.columns[0]: f for f in catalogue if len(f.columns) == 1}
    out = []
    for row in rows:
        numerator, denominator = resolve(row, fields)
        if missing_reason(row, (numerator, denominator), filled):
            continue
        out.append(build_figure(
            figure_id(row), name=row.name, numerator=numerator, denominator=denominator,
            scale=row.scale, unit=row.unit, direction=row.direction, theme=row.theme,
            numerator_label=row.numerator_label, denominator_label=row.denominator_label, parts=parts))
    return out
