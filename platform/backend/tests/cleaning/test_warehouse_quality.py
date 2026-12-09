"""Census and HMIS Clean replies carry the quality score, and it is saved per survey."""
import itertools

import pandas as pd
import pytest
from sqlalchemy import inspect, text

from app.modules.census_warehouse import service as census
from app.modules.census_warehouse import schema as CS
from app.modules.cleaning import quality
from app.modules.hmis_warehouse import service as hmis
from app.modules.hmis_warehouse import schema as HS

_surveys = itertools.count(9300)
_LAYERS = (CS.RAW, CS.CLEAN, HS.RAW, HS.CLEAN)


@pytest.fixture(autouse=True)
def _own_layer_tables(db):
    """Drop the layer tables these tests create: other tests build their own
    narrow hmis_raw with CREATE TABLE IF NOT EXISTS and must not find ours."""
    existed = {t for t in _LAYERS if inspect(db.connection()).has_table(t)}
    db.rollback()
    yield
    db.rollback()
    for t in _LAYERS:
        if t not in existed:
            db.execute(text(f'DROP TABLE IF EXISTS "{t}"'))
    db.commit()


def _seed(db, append, table: str, rows: list[dict]) -> None:
    append(db.connection(), table, pd.DataFrame(rows))
    db.commit()


def test_census_clean_scores_and_saves(db):
    s = next(_surveys)
    meta = {"_dataset_id": f"ds-c{s}", "_ingested_at": "2026-12-08T00:00:00", "survey_id": s,
            "level": "district"}
    rows = [
        {**meta, "state_name": "Bihar", "district_name": "Patna", "total_population": "1,000"},
        {**meta, "state_name": "Bihar", "district_name": "Gaya", "total_population": "NA"},
        {**meta, "state_name": "Bihar", "district_name": "Gaya", "total_population": "NA"},
        {**meta, "state_name": "Bihar", "district_name": "Nowhere", "total_population": "300"},
    ]
    _seed(db, census._append, CS.RAW, rows)
    q = census.build_clean(db, survey_id=s)["quality"]
    assert q["rows_before"] == 4 and q["rows_after"] == 3
    assert q["checks"]["unique"] == {"label": "Unique rows", "before": 75.0, "after": 100.0, "removed": 1}
    assert q["checks"]["numbers"]["before"] == 0.0 and q["checks"]["numbers"]["after"] == 100.0
    assert q["checks"]["places"]["before"] == q["checks"]["places"]["after"] == round(100 * 2 / 3, 1)
    assert q["checks"]["places"]["unrecognised"] == 1
    assert q["after"] > q["before"]
    saved = quality.history(db, "census", s)
    assert len(saved) == 1 and saved[0]["before"] == q["before"] and saved[0]["after"] == q["after"]


def test_census_clean_for_every_survey_is_not_saved(db, monkeypatch):
    saved = []
    monkeypatch.setattr(quality, "record", lambda db, c, survey_id, q, **k: saved.append(survey_id))
    s = next(_surveys)
    _seed(db, census._append, CS.RAW, [{"_dataset_id": f"ds-c{s}", "_ingested_at": "2026-12-08",
                                        "survey_id": s, "level": "district", "state_name": "Bihar",
                                        "district_name": "Patna", "total_population": 1}])
    census.build_clean(db, survey_id=s)
    assert saved == [s]


def test_hmis_clean_adds_counts_across_datasets(db):
    s = next(_surveys)

    def meta(n):
        return {"_dataset_id": f"ds-h{s}-{n}", "_ingested_at": "2026-12-08T00:00:00", "survey_id": s}

    one = [{**meta(1), "level": "district", "parent_area": "Bihar", "area": "Patna", "anc_reg": 10.0},
           {**meta(1), "level": "district", "parent_area": "Bihar", "area": "Patna", "anc_reg": 10.0}]
    two = [{**meta(2), "level": "district", "parent_area": "Bihar", "area": "Gaya", "anc_reg": 5.0},
           {**meta(2), "level": "district", "parent_area": "Bihar", "area": "Nowhere", "anc_reg": None},
           {**meta(2), "level": "state", "parent_area": "India", "area": "_Bihar", "anc_reg": 50.0},
           {**meta(2), "level": "national", "parent_area": None, "area": "All India", "anc_reg": 500.0}]
    _seed(db, hmis._append, HS.RAW, one + two)
    q = hmis.build_clean(db, survey_id=s)["quality"]
    # 6 rows read over two datasets, one copy removed in the first
    assert (q["rows_before"], q["rows_after"]) == (6, 5)
    assert q["checks"]["unique"]["before"] == round(100 * 5 / 6, 1)
    # Patna, Gaya, Nowhere, Bihar (national row is no place): 3 of 4 recognised
    assert q["checks"]["places"]["after"] == 75.0 and q["checks"]["places"]["unrecognised"] == 1
    # a place's values are spread over several rows until master: no Filled-in check
    assert q["checks"]["filled"]["before"] is None and q["checks"]["filled"]["after"] is None
    assert quality.history(db, "hmis", s)[0]["after"] == q["after"]
