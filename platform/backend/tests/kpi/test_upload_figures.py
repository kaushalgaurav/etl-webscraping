"""Tests for counting and places of uploaded figures across KPIs, analytics, frame, metrics, and Nima."""
import pandas as pd

from app.modules.agent.capabilities.etl import indexing, tools
from app.modules.agent.scope import AgentScope
from app.modules.analytics.service import _time_columns
from app.modules.dashboard_report import frame as report_frame
from app.modules.kpi import service as kpi_service
from app.modules.kpi.service import KpiAggregateRequest
from app.modules.merging import run, store
from app.modules.workflows.etl import metrics
from app.modules.workflows.etl.config import KpiSettings
from tests.merging.test_merge_uploads import save_upload
from tests.web_warehouse.helpers import new_survey
from tests.web_warehouse.test_merge import GAYA, PATNA, hmis, put_master


def test_aggregate_counts_upload_once_per_district_year(db):
    """Review Focus 2: upload value 5 for Patna 2019-2020 on 2 HMIS period rows -> sum == 5."""
    s = new_survey()
    put_master("hmis_master", [
        {"survey_id": s, "unique_id": PATNA, "report_year": "2019-2020", "period": "MonthUpToJune", "deliveries": 3.0},
        {"survey_id": s, "unique_id": PATNA, "report_year": "2019-2020", "period": "MonthUpToMarch", "deliveries": 8.0},
    ])
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                    name="beds.csv", year="2019-2020", table_name="beds")
    run.run_merge(db, {"survey_id": s, "connectors": ["hmis"], "upload_tables": [u.key]})

    req = KpiAggregateRequest(
        survey_id=s,
        kpis=[{"id": "beds", "aggregation": "sum", "numerator": "upload_beds_beds"}],
        sources=[{"suffix": "_hmis", "place_key": ["unique_id"],
                  "time": ["report_year_hmis", "period_hmis"]}],
        time={"report_year_hmis": "2019-2020"},
    )
    out = kpi_service.aggregate_for_survey(db, req)
    assert out["overall"]["beds"]["value"] == 5.0


def test_upload_only_district_in_state_totals(db):
    """Review Focus 3: Gaya only in the upload -> state Bihar total includes it; dimensions include Gaya."""
    s = new_survey()
    put_master("hmis_master", [
        {"survey_id": s, "unique_id": PATNA, "report_year": "2019-2020", "period": "MonthUpToMarch",
         "state_name": "Bihar", "district_name": "Patna", "deliveries": 8.0},
    ])
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "5"], ["Gaya", "7"]],
                    name="beds.csv", year="2019-2020", table_name="beds")
    run.run_merge(db, {"survey_id": s, "connectors": ["hmis"], "upload_tables": [u.key]})

    req = KpiAggregateRequest(
        survey_id=s,
        kpis=[{"id": "beds", "aggregation": "sum", "numerator": "upload_beds_beds"}],
        sources=[{"suffix": "_hmis", "place_key": ["unique_id"],
                  "time": ["report_year_hmis", "period_hmis"]}],
        dimensions={
            "state": {"columns": ["state_name_hmis"]},
            "district": {"columns": ["district_name_hmis"]},
        },
        group_by=["state"],
        time={"report_year_hmis": "2019-2020"},
    )
    out = kpi_service.aggregate_for_survey(db, req)
    assert out["overall"]["beds"]["value"] == 12.0
    assert any(g["key"]["state"] == "Bihar" and g["kpis"]["beds"]["value"] == 12.0
               for g in out["groups"])

    # District dimension includes Gaya (upload-only)
    req_dist = req.model_copy(update={"group_by": ["district"]})
    out_dist = kpi_service.aggregate_for_survey(db, req_dist)
    districts = {g["key"]["district"] for g in out_dist["groups"]}
    assert "Gaya" in districts


def test_frame_prepare_reads_upload_places():
    df = pd.DataFrame([{
        "unique_id": GAYA,
        "upload_state_name": "Bihar",
        "upload_district_name": "Gaya",
        "upload_beds_beds": 7.0,
        "year": "2019-2020",
    }])
    prepared = report_frame.prepare(df)
    assert prepared[report_frame.STATE].item() == "Bihar"
    assert prepared[report_frame.DISTRICT].item() == "Gaya"


def test_refresh_metrics_include_upload_figures():
    df = pd.DataFrame([
        {"unique_id": PATNA, "year": "2019-2020", "report_year_hmis": "2019-2020",
         "period_hmis": "MonthUpToJune", "district_name_hmis": "Patna",
         "upload_state_name": "Bihar", "upload_district_name": "Patna",
         "upload_beds_beds": 5.0},
        {"unique_id": PATNA, "year": "2019-2020", "report_year_hmis": "2019-2020",
         "period_hmis": "MonthUpToMarch", "district_name_hmis": "Patna",
         "upload_state_name": "Bihar", "upload_district_name": "Patna",
         "upload_beds_beds": 5.0},
    ])
    settings = KpiSettings(dashboard_cards=False, template_themes=[], web_indicators=True)
    rows = metrics.compute_metric_rows(df, settings)
    keys = {r.metric_key for r in rows}
    assert "upload_beds_beds" in keys
    assert "upload_state_name" not in keys
    assert "upload_district_name" not in keys
    bed_rows = [r for r in rows if r.metric_key == "upload_beds_beds"]
    assert len(bed_rows) == 1
    assert bed_rows[0].value == 5.0


def test_analytics_time_column_for_upload():
    df = pd.DataFrame([{"year": "2019-2020", "upload_beds_beds": 5.0}])
    assert _time_columns(df, "upload_beds_beds") == ["year"]


def test_store_figure_order_upload_after_web():
    cols = ["upload_b", "web_a", "pop_census", "del_hmis", "other_col"]
    assert store.figure_order(cols) == ["pop_census", "del_hmis", "web_a", "upload_b", "other_col"]


def test_nima_aggregate_tool_one_year_at_a_time(db):
    s = new_survey()
    hmis(s)
    u1 = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                     name="beds19.csv", year="2019-2020", table_name="beds")
    u2 = save_upload(db, s, ["District", "Beds"], [["Patna", "9"]],
                     name="beds20.csv", year="2020-2021", table_name="beds")
    run.run_merge(db, {"survey_id": s, "connectors": ["hmis"], "upload_tables": [u1.key, u2.key]})

    scope = AgentScope(partner_id=1, user_id="u1", survey_id=s)
    res = tools._aggregate(db, scope, {"column": "upload_beds_beds", "agg": "sum"}, None)
    assert res["period"] == "2020-2021"
    assert res["overall"]["upload_beds_beds"]["value"] == 9.0


def test_indexing_skips_upload_places():
    df = pd.DataFrame([{
        "unique_id": PATNA,
        "upload_state_name": "Bihar",
        "upload_district_name": "Patna",
        "upload_state_id": 10,
        "upload_district_id": 1028,
        "upload_beds_beds": 5.0,
    }])
    cols = indexing.measure_columns(df)
    assert cols == ["upload_beds_beds"]
    assert indexing._base("upload_beds_beds") == ("upload_beds_beds", "upload")


def test_aggregate_names_the_uploaded_file(db):
    """Spec §9: /kpi/aggregate says which uploaded files its figures came from."""
    s = new_survey()
    put_master("hmis_master", [{"survey_id": s, "unique_id": PATNA, "report_year": "2019-2020",
                                "period": "MonthUpToMarch", "deliveries": 8.0}])
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                    name="district_beds.csv", year="2019-2020", table_name="beds")
    run.run_merge(db, {"survey_id": s, "connectors": ["hmis"], "upload_tables": [u.key]})
    req = KpiAggregateRequest(
        survey_id=s, kpis=[{"id": "beds", "aggregation": "sum", "numerator": "upload_beds_beds"},
                           {"id": "del", "aggregation": "sum", "numerator": "deliveries_hmis"}],
        sources=[{"suffix": "_hmis", "place_key": ["unique_id"],
                  "time": ["report_year_hmis", "period_hmis"]}],
        time={"report_year_hmis": "2019-2020", "period_hmis": "MonthUpToMarch"})
    out = kpi_service.aggregate_for_survey(db, req)
    assert out["files"] == {"beds": ["district_beds.csv"]}
