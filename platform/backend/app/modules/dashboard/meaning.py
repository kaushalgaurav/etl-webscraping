"""What each figure means for the dashboard: label, direction, theme, kind, plus
the dictionary's base / reported-only / reference / funnel steps.

Each field comes from the first of (spec §10):
  person      a correction someone saved (dash_figure_meta, *_how = "person")
  dictionary  the indicator dictionary (never stored; always current)
  assistant   the AI's suggestion stored by the dashboard_prepare job
  default     the figure's own value (Figure.label / direction / kind / domain)

Stored rows are keyed by a stable figure key, so a renamed Website table keeps
its corrections: "web:<table external id>:<field>", "rate:<formula>:<external id>".
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app.constants import indicator_dictionary as dictionary
from app.models import DashColumnKeys, DashFigureMeta, UploadMaster, UploadTable, WebMaster, WebTable
from app.modules.dashboard_report.figures import Figure
from app.modules.merging import figure_kinds
from app.modules.merging.figure_kinds import UPLOAD_KIND, WEB_KIND

log = logging.getLogger(__name__)

HOW = ("person", "dictionary", "assistant", "default")   # precedence, highest first
FIELDS = ("label", "direction", "theme", "kind")
_warned = False


@dataclass
class Meaning:
    figure_id: str
    key: str
    label: str
    direction: str
    theme: str | None
    kind: str
    base: str | None = None
    reported_only: bool = False
    reference: dict | None = None
    steps: tuple[str, ...] = ()
    how: dict[str, str] = field(default_factory=dict)


def stable_key(figure: Figure, fields: dict[str, str]) -> str:
    """`fields`: merged column -> "<key_kind>:<table external id>:<field>" (or legacy "<ext>:<field>")."""
    if figure.added:
        return figure.id   # kpi_<external id>: stable on its own
    if figure.derived and figure.columns and figure.columns[0] in fields:
        val = fields[figure.columns[0]]
        if any(val.startswith(f"{k.key_kind}:") for k in figure_kinds.KINDS):
            kind_part, rest = val.split(":", 1)
            external = rest.split(":", 1)[0]
            if kind_part == WEB_KIND.key_kind:
                return f"rate:{figure.concept}:{external}"
            return f"rate:{figure.concept}:{kind_part}:{external}"
        external = val.split(":", 1)[0]
        return f"rate:{figure.concept}:{external}"
    if figure.id in fields:
        val = fields[figure.id]
        if any(val.startswith(f"{k.key_kind}:") for k in figure_kinds.KINDS):
            return val
        return f"web:{val}"
    return figure.id


def _dictionary(figure: Figure) -> dict:
    """The dictionary's values for a figure ({} when it doesn't know it)."""
    concepts = dictionary.by_id()
    concept = None
    if figure.id.startswith("KPI-"):
        concept = concepts.get(f"kpi:{figure.id}")
    elif figure.concept:
        concept = concepts.get(figure.concept)
        if concept is None:
            formula = next((f for f in dictionary.FORMULAS if f.id == figure.concept), None)
            if formula is not None:
                num = concepts.get(formula.numerator)
                return {"direction": formula.direction, "kind": "rate",
                        "theme": num.theme if num else None}
    elif figure.group == "HMIS" and len(figure.columns) == 1 and figure.columns[0].endswith("_hmis"):
        concept = concepts.get(f"hmis:{figure.columns[0][:-5]}")
    if concept is None:
        return {}
    return {"direction": concept.direction, "kind": concept.kind, "theme": concept.theme,
            "base": concept.base, "reported_only": concept.reported_only,
            "reference": concept.reference, "steps": concept.steps}


def _default(figure: Figure, name: str):
    if name == "theme":
        return figure.domain or figure.group
    return getattr(figure, name)


def resolve(figures: list[Figure], stored: dict[str, dict], web_tables: dict[str, str]) -> dict[str, Meaning]:
    """`stored`: figure key -> a dash_figure_meta row as a dict."""
    out: dict[str, Meaning] = {}
    for f in figures:
        key = stable_key(f, web_tables)
        row = stored.get(key) or {}
        known = _dictionary(f)
        values, how = {}, {}
        for name in FIELDS:
            if row.get(f"{name}_how") == "person" and row.get(name):
                values[name], how[name] = row[name], "person"
            elif known.get(name):
                values[name], how[name] = known[name], "dictionary"
            elif row.get(f"{name}_how") == "assistant" and row.get(name):
                values[name], how[name] = row[name], "assistant"
            else:
                values[name], how[name] = _default(f, name), "default"
        steps = tuple(row.get("step_order") or ()) or tuple(known.get("steps") or ())
        out[f.id] = Meaning(figure_id=f.id, key=key, label=values["label"], direction=values["direction"],
                            theme=values["theme"], kind=values["kind"], base=known.get("base"),
                            reported_only=bool(known.get("reported_only")),
                            reference=known.get("reference"), steps=steps, how=how)
    return out


def _stored(db: Session, survey_id: int) -> dict[str, dict]:
    return _stored_from(db.query(DashFigureMeta).filter(DashFigureMeta.survey_id == survey_id).all())


def _stored_from(rows) -> dict[str, dict]:
    names = ("label", "direction", "theme", "kind")
    return {r.figure_key: {**{n: getattr(r, n) for n in names},
                           **{f"{n}_how": getattr(r, f"{n}_how") for n in names},
                           "step_order": r.step_order} for r in rows}


def _with_kind_prefix(val: str) -> str:
    if any(val.startswith(f"{k.key_kind}:") for k in figure_kinds.KINDS):
        return val
    return f"web:{val}"


def table_fields(db: Session, survey_id: int) -> dict[str, str]:
    """Merged column -> "<key_kind>:<table external id>:<field>" for Website and uploaded tables.

    The columns recorded right after the latest merge win: dashboard_master keeps
    a renamed table's (or feed figure's) old column until the next merge, and the
    current names would no longer match it."""
    return {**current_table_fields(db, survey_id), **recorded_table_fields(db, survey_id)}


def recorded_table_fields(db: Session, survey_id: int) -> dict[str, str]:
    try:
        row = db.query(DashColumnKeys).filter(DashColumnKeys.survey_id == survey_id).first()
    except (ProgrammingError, OperationalError):
        db.rollback()
        return {}
    return {col: _with_kind_prefix(val) for col, val in (row.keys or {}).items()} if row else {}


def record_table_fields(db: Session, survey_id: int, merged_dataset_id: str | None) -> None:
    """Remember the merged Website and uploaded columns as they are right after a merge."""
    row = db.query(DashColumnKeys).filter(DashColumnKeys.survey_id == survey_id).first()
    if row is None:
        row = DashColumnKeys(survey_id=survey_id)
        db.add(row)
    row.keys = current_table_fields(db, survey_id)
    row.merged_dataset_id = merged_dataset_id
    db.commit()


def current_table_fields(db: Session, survey_id: int) -> dict[str, str]:
    """Merged column -> key by the tables' current names (what the next merge will write)."""
    # Distinct (table id, indicator) pairs only: Postgres can't DISTINCT over JSON columns.
    out: dict[str, str] = {}
    web_pairs = (db.query(WebMaster.web_table_id, WebMaster.indicator)
                 .join(WebTable, WebMaster.web_table_id == WebTable.id)
                 .filter(WebTable.survey_id == survey_id).distinct().all())
    web_tables = {t.id: t for t in db.query(WebTable).filter(WebTable.survey_id == survey_id).all()}
    for table_id, indicator in web_pairs:
        table = web_tables.get(table_id)
        if table is None:
            continue
        meta = table.indicator_meta or {}
        name = next((k for k, m in meta.items() if (m or {}).get("name") == indicator), indicator)
        out[figure_kinds.merged_column(WEB_KIND, table.name, indicator)] = f"{WEB_KIND.key_kind}:{table.key}:{name}"

    upload_pairs = (db.query(UploadMaster.upload_table_id, UploadMaster.indicator)
                    .join(UploadTable, UploadMaster.upload_table_id == UploadTable.id)
                    .filter(UploadTable.survey_id == survey_id).distinct().all())
    upload_tables = {t.id: t for t in db.query(UploadTable).filter(UploadTable.survey_id == survey_id).all()}
    for table_id, indicator in upload_pairs:
        table = upload_tables.get(table_id)
        if table is None:
            continue
        out[figure_kinds.merged_column(UPLOAD_KIND, table.name, indicator)] = (
            f"{UPLOAD_KIND.key_kind}:{table.key}:{indicator}"
        )
    return out


def web_fields(db: Session, survey_id: int) -> dict[str, str]:
    """Website-only wrapper returning '<table external id>:<field>'."""
    return {col: val.split(":", 1)[1]
            for col, val in table_fields(db, survey_id).items()
            if val.startswith(f"{WEB_KIND.key_kind}:")}


def recorded_web_fields(db: Session, survey_id: int) -> dict[str, str]:
    return {col: val.split(":", 1)[1]
            for col, val in recorded_table_fields(db, survey_id).items()
            if val.startswith(f"{WEB_KIND.key_kind}:")}


def record_web_fields(db: Session, survey_id: int, merged_dataset_id: str | None) -> None:
    record_table_fields(db, survey_id, merged_dataset_id)


def current_web_fields(db: Session, survey_id: int) -> dict[str, str]:
    return {col: val.split(":", 1)[1]
            for col, val in current_table_fields(db, survey_id).items()
            if val.startswith(f"{WEB_KIND.key_kind}:")}


def load(db: Session, survey_id: int, figures: list[Figure]) -> dict[str, Meaning]:
    global _warned
    try:
        stored = _stored(db, survey_id)
    except (ProgrammingError, OperationalError) as exc:
        db.rollback()
        if not _warned:
            log.warning("dash_figure_meta is missing (migration c91d2e7a5f30 not applied?): %s", exc)
            _warned = True
        stored = {}
    return resolve(figures, stored, table_fields(db, survey_id))


def themes(meanings: dict[str, Meaning]) -> dict[str, str]:
    """Figure id -> theme."""
    return {fid: m.theme for fid, m in meanings.items() if m.theme}
