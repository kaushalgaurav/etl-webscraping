"""dashboard_state: a survey's state-level live values, one row per state per
financial year, columns named like dashboard_master's website columns
(`web_<table>_<indicator>`). Rebuilt from web_master's state rows on every
merge; the portal reads it the way it reads dashboard_master.

Only the source's own state figures go here; district values are never summed
into a state figure.
"""
import pandas as pd
from sqlalchemy.orm import Session

from app.crud import dataset as dataset_crud
from app.models import WebMaster, WebTable
from app.models.web_base import parse_key
from app.modules.merging.schema import DASHBOARD_STATE_TABLE
from app.modules.merging.web_join import web_column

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
                            "column": web_column(t.name, r.indicator), "value": r.value})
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
    dataset_crud.clear_survey(db, DASHBOARD_STATE_TABLE, survey_id)
    if frame.empty:
        return 0
    dataset_crud.persist_dataframe(
        db, frame, name=f"Dashboard state - survey {survey_id}", stage="master",
        connector=MERGE_CONNECTOR, source_ref=None, table_name=DASHBOARD_STATE_TABLE,
        survey_id=survey_id)
    return int(len(frame))
