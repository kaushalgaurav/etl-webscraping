"""From upload to every screen: one survey with Census, HMIS, a Website table and two uploaded
tables (one workbook, two sheets), through Save → Clean → master → Merge, then the Dashboard,
the report, /kpi/aggregate, Nima's query view and an Auto refresh merge (spec §14)."""
import io

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import ScrapeFinding, UploadTable, WebRaw, WebTable
from app.modules.agent.query import view as query_view
from app.modules.dashboard import context as dashboard_context
from app.modules.merging import run, survey
from app.modules.upload_warehouse import service as upload_service
from app.modules.uploads import reading, saving, service, storage
from app.modules.workflows.etl import steps
from tests.scraping.test_files import xlsx
from tests.web_warehouse.helpers import new_survey
from tests.web_warehouse.test_merge import GAYA, PATNA, census, hmis, web
from tests.workflows.test_refresh_uploads import _ctx, hmis_config

client = TestClient(app)
WORKBOOK = xlsx({"Beds": [["District", "Beds"], ["Patna", 30], ["Gaya", 12]],
                 "Doctors": [["District", "Doctors"], ["Patna", 7], ["Gaya", 3]]})
BEDS, DOCTORS = "upload_district_data_beds_beds", "upload_district_data_doctors_doctors"


def upload_workbook(db, survey_id: int) -> list[UploadTable]:
    """district_data.xlsx sent, read, both sheets saved, cleaned and mastered."""
    batch, files = service.create_batch(db, [{"name": "district_data.xlsx", "size": len(WORKBOOK)}])
    storage.save_local(files[0], io.BytesIO(WORKBOOK), 10_000_000)
    service.start(db, batch.key)
    reading.run_read(db, batch.key, lambda _m: None)
    tables = service.manifest(db, batch.key)["tables"]
    items = [{"finding_id": t["finding_id"], "place_column": "District", "state_name": "Bihar",
              "year": "2019-2020", "name": f"District data {t['locator']['sheet']}"} for t in tables]
    saving.claim_for_import(db, batch.key, items)
    saved = saving.run_import(db, batch.key, survey_id, items)["items"]
    keys = [item["upload_table_id"] for item in saved]
    for key in keys:
        upload_service.build_clean(db, survey_id=survey_id, table=key)
        upload_service.build_master(db, survey_id=survey_id, table=key)
    db.expire_all()
    return [db.query(UploadTable).filter(UploadTable.external_id == service.parse_key(k)).one()
            for k in keys]


@pytest.fixture
def merged_survey(db):
    s = new_survey()
    census(s)
    hmis(s)
    website = web(db, s, [["Patna", "4"], ["Gaya", "2"]])
    before = [db.query(m).count() for m in (WebTable, WebRaw, ScrapeFinding)]
    uploads = upload_workbook(db, s)
    assert [db.query(m).count() for m in (WebTable, WebRaw, ScrapeFinding)] == before
    run.run_merge(db, {"survey_id": s, "connectors": ["census", "hmis"],
                       "web_tables": [website.key], "upload_tables": [u.key for u in uploads]})
    dashboard_context.invalidate(s)
    query_view._cache.clear()
    return s


def test_merged_columns(db, merged_survey):
    df = survey.load_dashboard(db, merged_survey)
    assert {BEDS, DOCTORS, "web_deliveries_home_deliveries"} <= set(df.columns)
    year = df[df.year == "2019-2020"]
    assert year[year.unique_id == PATNA][BEDS].item() == 30
    assert year[year.unique_id == GAYA][DOCTORS].item() == 3


def test_dashboard_and_report_name_the_source(db, merged_survey):
    view = client.post(f"/dashboards/{merged_survey}/view", json={})
    assert view.status_code == 200, view.text
    meta = view.json()["meta"]
    assert {"Census", "HMIS", "Website", "Uploaded file"} <= set(meta["sources"])
    assert meta["files"] == ["district_data.xlsx"]
    summary = client.post("/dashboard-report/summary", json={"survey_id": merged_survey})
    assert summary.status_code == 200, summary.text
    assert summary.json()["meta"]["files"] == ["district_data.xlsx"]


def test_kpi_aggregate_counts_each_district_year_once(db, merged_survey):
    answer = client.post("/kpi/aggregate", json={
        "survey_id": merged_survey, "kpis": [{"id": "beds", "aggregation": "sum", "numerator": BEDS}],
        "sources": [{"suffix": "_hmis", "place_key": ["unique_id"],
                     "time": ["report_year_hmis", "period_hmis"]}],
        "time": {"report_year_hmis": "2019-2020", "period_hmis": "MonthUpToMarch"}})
    assert answer.status_code == 200, answer.text
    assert answer.json()["overall"]["beds"]["value"] == 42   # Patna 30 + Gaya 12, once each
    assert answer.json()["files"] == {"beds": ["district_data.xlsx"]}


def test_nima_reads_uploads_on_their_own(db, merged_survey):
    view = query_view.get_view(db, merged_survey)
    where = {f.column: f.table for f in view.figures}
    assert where[BEDS] == where[DOCTORS] == "uploads"
    assert where["web_deliveries_home_deliveries"] == "web"
    assert len(view.tables["uploads"]) > 0


def test_refresh_merge_keeps_both_uploaded_tables(db, merged_survey):
    ctx = _ctx(db, merged_survey, hmis_config(merged_survey))
    ctx.state["rebuilt"] = ["hmis"]
    assert steps.merge(ctx).status == "succeeded"
    df = survey.load_dashboard(db, merged_survey)
    assert {BEDS, DOCTORS} <= set(df.columns)
