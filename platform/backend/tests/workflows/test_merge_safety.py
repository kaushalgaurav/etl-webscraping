"""A merge that fails while writing must leave the survey's dashboard rows as they were.

(Final review of Plan 1, Critical 1: the old rows were deleted and committed
before the new ones were written.)
"""
import pandas as pd
import pytest
from sqlalchemy import inspect, text

from app.crud import dataset as dataset_crud
from app.modules.merging import run as merge_run, survey


def _dashboard_rows(db, survey_id):
    conn = db.connection()
    if not inspect(conn).has_table("dashboard_master"):
        return 0
    return conn.execute(text('SELECT COUNT(*) FROM dashboard_master WHERE survey_id = :s'),
                        {"s": survey_id}).scalar()


@pytest.fixture
def masters(monkeypatch):
    census = pd.DataFrame({"unique_id": [1, 2], "total_population_both_sexes": [10, 20]})
    hmis = pd.DataFrame({"unique_id": [1, 2], "anc_reg": [3, 4]})
    monkeypatch.setattr(survey, "available_connectors", lambda db, sid: ["census", "hmis"])
    monkeypatch.setattr(survey, "load_master",
                        lambda db, connector, sid: census if connector == "census" else hmis)


def test_failed_write_keeps_old_dashboard_rows(db, masters, monkeypatch):
    merge_run.run_merge(db, {"survey_id": 2201})
    assert _dashboard_rows(db, 2201) == 2

    def broken(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(dataset_crud, "persist_dataframe", broken)
    with pytest.raises(RuntimeError):
        merge_run.run_merge(db, {"survey_id": 2201})
    db.rollback()
    assert _dashboard_rows(db, 2201) == 2


def test_successful_remerge_replaces_rows(db, masters):
    merge_run.run_merge(db, {"survey_id": 2202})
    merge_run.run_merge(db, {"survey_id": 2202})
    assert _dashboard_rows(db, 2202) == 2


def test_failed_reclean_keeps_dashboard_rows(db, masters, monkeypatch):
    merge_run.run_merge(db, {"survey_id": 2203})
    monkeypatch.setattr(dataset_crud, "persist_dataframe",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full")))
    with pytest.raises(RuntimeError):
        merge_run.run_clean(db, {"survey_id": 2203})
    db.rollback()
    assert _dashboard_rows(db, 2203) == 2
