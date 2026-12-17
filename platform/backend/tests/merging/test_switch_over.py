"""Every door into dashboard_master / dashboard_state goes through the figures bundle store."""
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app.crud import dataset as dataset_crud
from app.main import app
from app.models import Dataset
from app.modules.live_feeds import state_dashboard
from app.modules.merging import run, store, survey
from app.modules.reports import router as reports_router

from tests.web_warehouse.helpers import new_survey
from tests.web_warehouse.test_merge import census, hmis

client = TestClient(app)
MASTER = "dashboard_master"


def merge(db, s):
    census(s)
    hmis(s)
    dataset, _ = run.run_merge(db, {"survey_id": s, "connectors": ["census", "hmis"]})
    return dataset


def put(db, s, frame, table=MASTER):
    return dataset_crud.persist_dataframe(
        db, frame, name=f"test {s}", stage="master", connector="merge", source_ref=None,
        table_name=table, survey_id=s)


def test_merge_writes_bundle_and_reads_back(db):
    s = new_survey()
    merge(db, s)
    df = survey.load_dashboard(db, s)
    assert {"deliveries_hmis", "total_population_census"} <= set(df.columns)
    assert "figures" not in df.columns
    names = {c["name"] for c in inspect(db.connection()).get_columns(MASTER)}
    assert names == {"id", *store.ADDRESS[MASTER], "figures"}


def test_merge_2000_new_figures(db, monkeypatch):
    other = new_survey()
    merge(db, other)
    before = survey.load_dashboard(db, other)

    s = new_survey()
    wide = pd.DataFrame({"unique_id": [1028, 1034],
                         **{f"figure_{i}": [float(i), float(i) + 0.5] for i in range(2000)}})
    deliveries = pd.DataFrame({"unique_id": [1028, 1034], "anc_reg": [3.0, 4.0]})
    monkeypatch.setattr(survey, "available_connectors", lambda db, sid: ["census", "hmis"])
    monkeypatch.setattr(survey, "load_master",
                        lambda db, connector, sid: wide if connector == "census" else deliveries)
    run.run_merge(db, {"survey_id": s})
    got = survey.load_dashboard(db, s)
    assert sum(c.startswith("figure_") for c in got.columns) == 2000
    assert store.compare(before, survey.load_dashboard(db, other)) == []


def test_refused_write_keeps_old_rows(db, monkeypatch):
    s = new_survey()
    merge(db, s)
    rows = len(survey.load_dashboard(db, s))

    def refuse(*args, **kwargs):
        raise store.StoreShapeError("old shape")

    monkeypatch.setattr(store, "write", refuse)
    with pytest.raises(store.StoreShapeError):
        merge(db, s)
    db.rollback()
    assert len(survey.load_dashboard(db, s)) == rows


def test_dataset_rows_endpoint_on_merge_card(db):
    s = new_survey()
    dataset = merge(db, s)
    got = client.get(f"/datasets/{dataset.id}/rows", params={"limit": 2}).json()
    assert got["total"] == dataset.row_count and len(got["rows"]) == 2
    assert "_dataset_id" not in got["rows"][0] and "figures" not in got["rows"][0]
    assert "deliveries_hmis" in got["rows"][0]


def test_merged_data_view(db):
    s, other = new_survey(), new_survey()
    merge(db, s)
    put(db, other, pd.DataFrame({"unique_id": [1028.0], "b_only_hmis": [1.0]}))
    got = client.get("/datasets/merge", params={"survey_id": s, "limit": 1,
                                                "level_census": "district"})
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["total"] >= 1 and len(body["rows"]) == 1
    assert "b_only_hmis" not in body["columns"] and "deliveries_hmis" in body["columns"]
    assert all(r["level_census"] == "district" for r in body["rows"])
    assert client.get("/datasets/merge", params={"survey_id": s, "nope_hmis": "1"}).status_code == 400


def test_layer_csv_export(db, monkeypatch, tmp_path):
    s = new_survey()
    merge(db, s)
    monkeypatch.setattr(reports_router, "EXPORTS_DIR", tmp_path)
    got = reports_router._export_layer(db, MASTER, s)
    csv = pd.read_csv(got["files"][0]["path"])
    assert len(csv) == len(survey.load_dashboard(db, s)) == got["rows"]
    assert "deliveries_hmis" in csv.columns and "figures" not in csv.columns


def test_dataset_ids_merge_reads_merge_card(db):
    s = new_survey()
    card = merge(db, s)
    extra = dataset_crud.persist_dataframe(
        db, pd.DataFrame({"unique_id": [1028.0, 1034.0], "extra_value": [1.0, 2.0]}),
        name="extra", stage="master", connector="test", source_ref=None)
    dataset, _ = run.run_merge(db, {"dataset_ids": [card.id, extra.id]})
    try:
        merged = dataset_crud.load_dataframe(dataset)
        # Merging named datasets suffixes each column with its source's name.
        assert any(c.startswith("deliveries_hmis") for c in merged.columns)
        assert not any(c.startswith("figures") for c in merged.columns)
    finally:
        # Other tests expect the shared test database to hold no ds_ tables.
        for made in (dataset, extra):
            db.execute(text(f'DROP TABLE IF EXISTS "{made.table_name}"'))
            db.delete(made)
        db.commit()


def test_clean_all_surveys_keeps_survey_ids(db, monkeypatch):
    frame = pd.DataFrame({"survey_id": [1, 2], "_dataset_id": ["a", "b"],
                          "_ingested_at": [pd.Timestamp("2026-12-01")] * 2,
                          "unique_id": [1028.0, 1034.0], "x_hmis": [1.0, 2.0]})
    monkeypatch.setattr(survey, "load_dashboard", lambda db, sid: frame.copy())
    monkeypatch.setattr(survey, "clear_dashboard", lambda db, sid, commit=True: 0)
    seen = {}

    def capture(db, df, **kwargs):
        seen["df"] = df
        raise RuntimeError("stop here")

    monkeypatch.setattr(dataset_crud, "persist_dataframe", capture)
    with pytest.raises(RuntimeError, match="stop here"):
        run.run_clean(db, {})
    assert list(seen["df"]["survey_id"]) == [1, 2]


def test_state_dashboard_round_trip(db, monkeypatch):
    s = new_survey()
    frame = pd.DataFrame({"state_id": [10, 18], "state_name": ["Bihar", "Assam"],
                          "year": ["2026-2027"] * 2, "web_nha_cards_cards": [100.0, 50.0]})
    monkeypatch.setattr(state_dashboard, "state_frame", lambda db, sid, ids=None: frame.copy())
    assert state_dashboard.build(db, s) == 2
    got = state_dashboard.load(db, s)
    assert list(got["state_id"]) == [10.0, 18.0]
    assert list(got["web_nha_cards_cards"]) == [100.0, 50.0]
    assert "figures" not in got.columns


def test_refused_state_write_keeps_old_rows(db, monkeypatch):
    s = new_survey()
    frame = pd.DataFrame({"state_id": [10], "state_name": ["Bihar"], "year": ["2026-2027"],
                          "web_nha_cards_cards": [100.0]})
    monkeypatch.setattr(state_dashboard, "state_frame", lambda db, sid, ids=None: frame.copy())
    state_dashboard.build(db, s)

    def refuse(*args, **kwargs):
        raise store.StoreShapeError("old shape")

    monkeypatch.setattr(store, "write", refuse)
    with pytest.raises(store.StoreShapeError):
        state_dashboard.build(db, s)
    db.rollback()
    assert len(state_dashboard.load(db, s)) == 1


def test_old_shape_answers_503_with_the_message(db, monkeypatch):
    s = new_survey()
    merge(db, s)

    def refuse(conn, name):
        raise store.StoreShapeError(store.SHAPE_MESSAGE.format(table=name))

    monkeypatch.setattr(store, "check_shape", refuse)  # what every door hits before the migration
    got = client.get("/datasets/merge", params={"survey_id": s})
    got2 = client.get(f"/dashboards/{s}/filters")
    for resp in (got, got2):
        assert resp.status_code == 503, resp.text
        assert "alembic upgrade head" in resp.json()["detail"]
