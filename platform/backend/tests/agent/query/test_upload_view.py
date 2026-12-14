"""Tests for Nima's `uploads` table in query/view, checks, describe_data, and run_query."""
import pytest

from app.modules.agent.capabilities.etl import query_tools
from app.modules.agent.query import checks, view as view_mod
from app.modules.agent.scope import AgentScope
from app.modules.merging import run
from app.modules.web_warehouse import service as web_service
from tests.merging.test_merge_uploads import save_upload
from tests.web_warehouse.helpers import new_survey, saved_table
from tests.web_warehouse.test_merge import PATNA, hmis


def test_view_has_uploads_table(db):
    s = new_survey()
    hmis(s)
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                    name="beds.csv", year="2019-2020", table_name="Beds")
    run.run_merge(db, {"survey_id": s, "connectors": ["hmis"], "upload_tables": [u.key]})

    sv = view_mod.get_view(db, s)
    assert "uploads" in sv.tables
    tbl = sv.tables["uploads"]
    assert {"district_id", "year"}.issubset(tbl.columns)
    assert any(f.table == "uploads" and f.column == "upload_beds_beds" for f in sv.figures)


def test_web_table_has_no_upload_figures(db):
    s = new_survey()
    w = saved_table(db, s, ["District", "Doctors"], [["Patna", "10"]], name="Doctors", year="2019-2020")
    web_service.build_clean(db, survey_id=s, table=w.key)
    web_service.build_master(db, survey_id=s, table=w.key)
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                    name="beds.csv", year="2019-2020", table_name="Beds")
    run.run_merge(db, {"survey_id": s, "connectors": [],
                       "web_tables": [w.key], "upload_tables": [u.key]})

    sv = view_mod.get_view(db, s)
    assert "web" in sv.tables and "uploads" in sv.tables
    web_figs = {f.column for f in sv.figures if f.table == "web"}
    upload_figs = {f.column for f in sv.figures if f.table == "uploads"}
    assert "web_doctors_doctors" in web_figs
    assert "upload_beds_beds" not in web_figs
    assert "upload_beds_beds" in upload_figs
    assert "web_doctors_doctors" not in upload_figs


def test_aggregate_over_years_refused(db):
    s = new_survey()
    hmis(s)
    u1 = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                     name="beds19.csv", year="2019-2020", table_name="Beds")
    u2 = save_upload(db, s, ["District", "Beds"], [["Patna", "9"]],
                     name="beds20.csv", year="2020-2021", table_name="Beds")
    run.run_merge(db, {"survey_id": s, "connectors": ["hmis"], "upload_tables": [u1.key, u2.key]})

    sv = view_mod.get_view(db, s)
    fig = next(f for f in sv.figures if f.column == "upload_beds_beds")
    scope = AgentScope(partner_id=1, user_id="u1", survey_id=s)

    with pytest.raises(query_tools.ToolError, match="years"):
        query_tools.run_query(db, scope, {
            "sql": f"SELECT SUM({fig.name}) AS total FROM uploads",
            "explain": "Sum beds across all years",
        })

    ok = query_tools.run_query(db, scope, {
        "sql": f"SELECT SUM({fig.name}) AS total FROM uploads WHERE year = '2019-2020'",
        "explain": "Sum beds for 2019-2020",
    })
    assert ok["rows"][0]["total"] == 5.0


def test_describe_data_labels_source(db):
    s = new_survey()
    hmis(s)
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                    name="beds.csv", year="2019-2020", table_name="Beds")
    run.run_merge(db, {"survey_id": s, "connectors": ["hmis"], "upload_tables": [u.key]})

    scope = AgentScope(partner_id=1, user_id="u1", survey_id=s)
    desc = query_tools.describe_data(db, scope, {"text": "beds"})
    uploads_meta = next(t for t in desc["tables"] if t["name"] == "uploads")
    assert "uploaded files" in uploads_meta["description"]
    assert any(f["table"] == "uploads" and f["name"] == "beds" for f in desc["figures"])


def test_flagged_values_rule(db):
    s = new_survey()
    hmis(s)
    u = save_upload(db, s, ["District", "Pct coverage"], [["Patna", "125"]],
                    name="cov.csv", year="2019-2020", table_name="Cov")
    run.run_merge(db, {"survey_id": s, "connectors": ["hmis"], "upload_tables": [u.key]})

    sv = view_mod.get_view(db, s)
    fig = next(f for f in sv.figures if f.table == "uploads")
    assert fig.flag_column is not None
    with pytest.raises(checks.QueryRefused, match="IS NULL"):
        checks.check(sv, f"SELECT district, {fig.name} FROM uploads ORDER BY {fig.name} DESC")
    checks.check(sv, f"SELECT district, {fig.name} FROM uploads WHERE {fig.flag_column} IS NULL "
                     f"ORDER BY {fig.name} DESC")
