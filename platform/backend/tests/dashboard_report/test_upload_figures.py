"""Tests for Dashboard and PDF reports with uploaded figures."""
from fastapi.testclient import TestClient

from app.main import app
from app.models import UploadMaster, WebMaster
from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import i18n
from app.modules.dashboard_report import service as report_service
from app.modules.dashboard_report import webinfo
from app.modules.kpi import suggestions
from app.modules.merging import run
from app.modules.web_warehouse import service as web_service
from tests.merging.test_merge_uploads import save_upload
from tests.web_warehouse.helpers import new_survey, saved_table
from tests.web_warehouse.test_merge import PATNA, census, hmis

client = TestClient(app)


def test_uploaded_figure_group_and_label(db):
    s = new_survey()
    hmis(s)
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                    name="district_data.xlsx", year="2019-2020", table_name="District Data")
    run.run_merge(db, {"survey_id": s, "connectors": ["hmis"], "upload_tables": [u.key]})

    ctx = report_service.load_context(db, s)
    beds = next(f for f in ctx.figures if f.id == "upload_district_data_beds")
    assert beds.group == "Uploaded file"
    assert "upload_" not in beds.label
    assert "Beds" in beds.label


def test_meta_sources_name_both(db):
    s = new_survey()
    w = saved_table(db, s, ["District", "Doctors"], [["Patna", "10"]], name="Doctors", year="2019-2020")
    web_service.build_clean(db, survey_id=s, table=w.key)
    web_service.build_master(db, survey_id=s, table=w.key)
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                    name="beds.csv", year="2019-2020", table_name="Beds")
    run.run_merge(db, {"survey_id": s, "connectors": [],
                       "web_tables": [w.key], "upload_tables": [u.key]})

    resp = client.post(f"/dashboards/{s}/view", json={})
    assert resp.status_code == 200, resp.text
    sources = resp.json()["meta"]["sources"]
    assert "Website" in sources
    assert "Uploaded file" in sources


def test_rates_pair_only_within_one_file(db):
    s = new_survey()
    # Two counts in one uploaded file -> derived rate
    u1 = save_upload(db, s, ["District", "Maternal deaths", "Deliveries"],
                     [["Patna", "2", "100"]], name="maternal.xlsx", year="2019-2020",
                     table_name="Maternal")
    # One count in a second file
    u2 = save_upload(db, s, ["District", "High risk pregnancies"],
                     [["Patna", "10"]], name="hrp.xlsx", year="2019-2020",
                     table_name="HRP")
    # Website count
    w = saved_table(db, s, ["District", "Deliveries"], [["Patna", "100"]],
                    name="Web Del", year="2019-2020")
    web_service.build_clean(db, survey_id=s, table=w.key)
    web_service.build_master(db, survey_id=s, table=w.key)

    run.run_merge(db, {"survey_id": s, "connectors": [],
                       "web_tables": [w.key], "upload_tables": [u1.key, u2.key]})
    ctx = report_service.load_context(db, s)
    rates = [f for f in ctx.figures if f.derived]
    # Maternal deaths / Deliveries in u1 pairs; HRP in u2 does not pair with Deliveries in u1 or w
    assert any(f.group == "Uploaded file" and f.table_id == f"upload:{u1.id}" for f in rates)
    for r in rates:
        num, den = r.columns
        assert (num.startswith("upload_") and den.startswith("upload_")) or (
            num.startswith("web_") and den.startswith("web_"))


def test_same_integer_ids_do_not_pair(db):
    """Review Focus 1: web_tables.id == upload_tables.id must never pair or collide."""
    w_info = webinfo.TableInfo(table_id=1, table_name="w", site="site.in",
                               figure="Maternal deaths", kind="count", admin_kind=False,
                               undated=False, as_of=None, source_kind="web")
    u_info = webinfo.TableInfo(table_id=1, table_name="u", site="upload:f.xlsx",
                               figure="Deliveries", kind="count", admin_kind=False,
                               undated=False, as_of=None, source_kind="upload")
    w_fig = figs._table_figure(figs.figure_kinds.WEB_KIND, "web_w_maternal_deaths",
                               "w · Maternal deaths", "count", w_info, False)
    u_fig = figs._table_figure(figs.figure_kinds.UPLOAD_KIND, "upload_u_deliveries",
                               "u · Deliveries", "count", u_info, False)
    assert w_fig.table_id != u_fig.table_id
    assert not figs._pairable(w_fig, u_fig)
    rates = figs.derived_rates([w_fig, u_fig], {"web_w_maternal_deaths": 5.0, "upload_u_deliveries": 100.0})
    assert rates == []


def test_pdf_notes_name_the_file(db):
    s = new_survey()
    census(s)
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "5"], ["NowherePlace", "3"]],
                    name="district_data.xlsx", year="2019-2020", table_name="District Data")
    run.run_merge(db, {"survey_id": s, "connectors": ["census"], "upload_tables": [u.key]})

    resp = client.post("/dashboard-report/summary", json={"survey_id": s})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "Uploaded file" in data["meta"]["sources"]
    assert "NowherePlace" in data["meta"]["unmatched"]


def test_hindi_group_label():
    tr = i18n.text("hi")
    assert tr("Uploaded file") == "अपलोड की गई फ़ाइल"


def test_suggestions_pairing_uses_kind(db):
    u_fig = figs.Figure(id="upload_a_b", label="B", group="Uploaded file", unit="",
                        kind="count", direction="neutral",
                        spec={"id": "upload_a_b", "aggregation": "sum", "numerator": "upload_a_b"},
                        columns=["upload_a_b"], table_id="upload:1", site="upload:a.csv")
    w_fig = figs.Figure(id="web_a_c", label="C", group="Website", unit="",
                        kind="count", direction="neutral",
                        spec={"id": "web_a_c", "aggregation": "sum", "numerator": "web_a_c"},
                        columns=["web_a_c"], table_id=1, site="a.in")
    assert not suggestions.allowed(u_fig, w_fig)
    assert not suggestions.allowed(w_fig, u_fig)


def test_notes_name_the_uploaded_file(db):
    """Spec §9: the Dashboard and the PDF's Notes & Sources name the uploaded file."""
    from app.modules.dashboard_report import render

    s = new_survey()
    census(s)
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                    name="district_data.xlsx", year="2019-2020", table_name="District Data")
    run.run_merge(db, {"survey_id": s, "connectors": ["census"], "upload_tables": [u.key]})

    view = client.post(f"/dashboards/{s}/view", json={}).json()
    assert view["meta"]["files"] == ["district_data.xlsx"]
    summary = client.post("/dashboard-report/summary", json={"survey_id": s}).json()
    assert summary["meta"]["files"] == ["district_data.xlsx"]
    assert "Uploaded files: district_data.xlsx" in render.html(view, design="blocks",
                                                               survey_name="S", maps={})


def test_no_files_without_uploads(db):
    s = new_survey()
    census(s)
    hmis(s)
    run.run_merge(db, {"survey_id": s, "connectors": ["census", "hmis"]})
    assert client.post(f"/dashboards/{s}/view", json={}).json()["meta"]["files"] == []


def test_hindi_uploaded_files_line():
    assert i18n.text("hi")("Uploaded files: {files}", files="a.xlsx") == "अपलोड की गई फ़ाइलें: a.xlsx"


def _fig(column: str, label: str, group: str, kind: str = "count", direction: str = "neutral"):
    table = column.split("_")[1]
    return figs.Figure(id=column, label=label, group=group, unit="", kind=kind, direction=direction,
                       spec={"id": column, "aggregation": "sum", "numerator": column},
                       columns=[column], table_id=f"upload:{table}" if group == "Uploaded file" else 1)


def test_cards_take_one_figure_per_uploaded_table():
    """Final review: uploaded figures get the Website treatment: one card per table first."""
    many = [_fig(f"upload_beds_f{i}", f"Beds · F{i}", "Uploaded file") for i in range(6)]
    other = _fig("upload_staff_doctors", "Staff · Doctors", "Uploaded file")
    cards = figs.default_cards(many + [other])
    assert cards[:2] == ["upload_beds_f0", "upload_staff_doctors"]


def test_same_table_name_on_web_and_upload_are_separate_tables_for_cards():
    web = [_fig(f"web_beds_f{i}", f"Beds · F{i}", "Website") for i in range(6)]
    u = _fig("upload_beds_f0", "Beds · F0", "Uploaded file")
    assert figs.default_cards(web + [u])[:2] == ["web_beds_f0", "upload_beds_f0"]


def test_uploaded_rate_can_be_the_headline():
    count = _fig("upload_beds_beds", "Beds · Beds", "Uploaded file")
    rate = _fig("upload_beds_occupancy", "Beds · Occupancy", "Uploaded file", kind="rate", direction="up")
    assert figs.default_headline([count, rate], ["upload_beds_beds"]) == "upload_beds_occupancy"


def test_website_label_kept_when_a_same_named_file_is_uploaded(db):
    """Final review: an upload never renames a Website figure; the uploaded one says what it is."""
    s = new_survey()
    w = saved_table(db, s, ["District", "Beds"], [["Patna", "10"]], name="beds", year="2019-2020")
    web_service.build_clean(db, survey_id=s, table=w.key)
    web_service.build_master(db, survey_id=s, table=w.key)
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                    name="beds.csv", year="2019-2020", table_name="beds")
    run.run_merge(db, {"survey_id": s, "connectors": [], "web_tables": [w.key],
                       "upload_tables": [u.key]})
    labels = {f.id: f.label for f in report_service.load_context(db, s).figures}
    assert labels["web_beds_beds"] == "Beds"
    assert labels["upload_beds_beds"] == "Beds (uploaded file)"
