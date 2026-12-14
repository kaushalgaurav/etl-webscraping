"""dashboard_state: a survey's state-level live values, one row per state per
financial year, columns named exactly like dashboard_master's website columns
(`merged_column`: snake_case of `web_<table>_<indicator>`). Rebuilt from web_master's state rows on every
merge; the portal reads it the way it reads dashboard_master.

Only the source's own state figures go here; district values are never summed
into a state figure.
"""
import pandas as pd
from sqlalchemy.orm import Session

from app.crud import dataset as dataset_crud
from app.models import WebMaster, WebTable
from app.models.web_base import parse_key
from app.modules.merging import store
from app.modules.merging.schema import DASHBOARD_STATE_TABLE
from app.modules.merging.web_join import merged_column

MERGE_CONNECTOR = "merge"


def state_frame(db: Session, survey_id: int, web_table_ids: list[str] | None = None) -> pd.DataFrame:
    q = db.query(WebTable).filter(WebTable.survey_id == survey_id, WebTable.kind == "feed")
    tables = q.all()
    if web_table_ids is not None:
        keys = {parse_key(k) for k in web_table_ids}
        tables = [t for t in tables if t.external_id in keys]
    records = []
    for t in tables:
        for r in (db.query(WebMaster)
                  .filter(WebMaster.web_table_id == t.id, WebMaster.level == "state").all()):
            records.append({"state_id": r.state_id, "state_name": r.state_name, "year": r.year,
                            "column": merged_column(t.name, r.indicator), "value": r.value})
    if not records:
        return pd.DataFrame()
    long = pd.DataFrame(records)
    wide = long.pivot_table(index=["state_id", "state_name", "year"], columns="column",
                            values="value", aggfunc="last").reset_index()
    wide.columns.name = None
    return wide


def build(db: Session, survey_id: int, web_table_ids: list[str] | None = None) -> int:
    """Replace the survey's dashboard_state rows; returns how many were written."""
    frame = state_frame(db, survey_id, web_table_ids)
    # Not committed on its own: persist_dataframe commits the delete and the new rows together,
    # so a write that fails (or is refused) leaves the survey's state rows as they were.
    dataset_crud.clear_survey(db, DASHBOARD_STATE_TABLE, survey_id, commit=False)
    if frame.empty:
        db.commit()
        return 0
    dataset_crud.persist_dataframe(
        db, frame, name=f"Dashboard state - survey {survey_id}", stage="master",
        connector=MERGE_CONNECTOR, source_ref=None, table_name=DASHBOARD_STATE_TABLE,
        survey_id=survey_id)
    return int(len(frame))


def column_kinds(db: Session, survey_id: int) -> dict[str, str]:
    """dashboard_state column -> count | rate | unknown, from each feed's indicators."""
    out = {}
    for t in db.query(WebTable).filter(WebTable.survey_id == survey_id, WebTable.kind == "feed"):
        for meta in (t.indicator_meta or {}).values():
            out[merged_column(t.name, meta.get("name") or "")] = meta.get("kind") or "unknown"
    return out


def load(db: Session, survey_id: int) -> pd.DataFrame:
    conn = db.connection()
    if not store.check_shape(conn, DASHBOARD_STATE_TABLE):
        return pd.DataFrame()
    return store.read(conn, DASHBOARD_STATE_TABLE, survey_id=survey_id)


def kpi_values(db: Session, survey_id: int, kpis: list[dict], group_by: list[str],
               year: str | None, district_columns: set[str] | None = None) -> dict:
    """The sources' own state figures for KPIs on dashboard_state columns: grouped
    by state, or an India total (counts only). A drill-down feed's column also has
    district values in dashboard_master; grouped by district those are used (the
    KPI is left to the explorer), never a state figure."""
    district_columns = district_columns or set()
    by_state_or_overall = not group_by or group_by[0] == "state"
    frame = load(db, survey_id)
    kinds = column_kinds(db, survey_id)
    out = {}
    for k in kpis:
        column = k["numerator"]
        if frame.empty or column not in frame.columns or k.get("denominator"):
            continue
        if column in district_columns and not by_state_or_overall:
            continue  # district figures exist: the explorer answers this one
        rows = frame[frame[column].notna()]
        chosen = year if year in set(rows["year"]) else (max(rows["year"]) if len(rows) else None)
        rows = rows[rows["year"] == chosen]
        kind = kinds.get(column, "unknown")
        entry = {"year": chosen, "kind": kind, "note": None}
        if kind == "count" and k["aggregation"] == "sum":
            entry["overall"] = {"value": float(rows[column].sum()), "note": "sum of states"}
        else:
            entry["overall"] = {"value": None,
                                "note": f"no India total for a {kind} figure; see each state"}
        if group_by and group_by[0] == "state":
            entry["groups"] = [{"state_id": int(r["state_id"]), "state_name": r["state_name"],
                                "value": float(r[column])}
                               for _, r in rows.sort_values("state_name").iterrows()]
        elif group_by:
            entry["groups"] = None
            entry["note"] = "state level only: this source has no district figures"
        else:
            entry["groups"] = []
        out[k["id"]] = entry
    return out
