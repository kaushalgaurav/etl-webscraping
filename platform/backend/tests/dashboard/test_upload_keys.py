"""Tests for stable keys and meanings of uploaded figures."""
from fastapi.testclient import TestClient

from app.main import app
from app.models import DashColumnKeys, DashKpi
from app.modules.dashboard import meaning, prepare
from app.modules.dashboard_report import added_kpis
from app.modules.merging import run
from app.modules.web_warehouse import service as web_service
from tests.merging.test_merge_uploads import save_upload
from tests.web_warehouse.helpers import new_survey, saved_table
from tests.web_warehouse.test_merge import census, hmis

client = TestClient(app)


def test_upload_figure_key_survives_rename(db):
    s = new_survey()
    hmis(s)
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                    name="beds.csv", year="2019-2020", table_name="Old Beds")
    run.run_merge(db, {"survey_id": s, "connectors": ["hmis"], "upload_tables": [u.key]})

    # Hide the uploaded figure via PATCH config
    v1 = client.post(f"/dashboards/{s}/view", json={}).json()["meta"]["config_version"]
    r = client.patch(f"/dashboards/{s}/config",
                     json={"based_on_version": v1, "hidden": ["upload_old_beds_beds"]})
    assert r.status_code == 200, r.text
    view1 = client.post(f"/dashboards/{s}/view", json={}).json()
    shown1 = {p["figure_id"] for sec in view1["sections"].values() for p in sec if "figure_id" in p}
    assert "upload_old_beds_beds" not in shown1

    # Rename the uploaded table and merge again
    r_ren = client.patch(f"/warehouse/upload/tables/{u.key}", json={"name": "New Beds"})
    assert r_ren.status_code == 200, r_ren.text
    run.run_merge(db, {"survey_id": s, "connectors": ["hmis"], "upload_tables": [u.key]})

    view2 = client.post(f"/dashboards/{s}/view", json={}).json()
    shown2 = {p["figure_id"] for sec in view2["sections"].values() for p in sec if "figure_id" in p}
    assert "upload_new_beds_beds" not in shown2


def test_web_meaning_never_on_upload(db):
    """Review Focus 5: Website and upload with same table name/field never share stored meanings."""
    s = new_survey()
    w = saved_table(db, s, ["District", "Beds"], [["Patna", "10"]], name="Beds", year="2019-2020")
    web_service.build_clean(db, survey_id=s, table=w.key)
    web_service.build_master(db, survey_id=s, table=w.key)
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "25"]],
                    name="beds.csv", year="2019-2020", table_name="Beds")
    run.run_merge(db, {"survey_id": s, "connectors": [],
                       "web_tables": [w.key], "upload_tables": [u.key]})

    # Set a person's label on the Website figure
    v1 = client.post(f"/dashboards/{s}/view", json={}).json()["meta"]["config_version"]
    r = client.patch(f"/dashboards/{s}/config", json={
        "based_on_version": v1,
        "figures": {"web_beds_beds": {"label": "Hospital beds (Web)"}},
    })
    assert r.status_code == 200, r.text

    figs1 = client.get(f"/dashboards/{s}/figures").json()
    by_id = {f["id"]: f for f in figs1}
    assert by_id["web_beds_beds"]["label"] == "Hospital beds (Web)"
    assert by_id["upload_beds_beds"]["label"] != "Hospital beds (Web)"

    # Set a person's label on the Uploaded figure -> Website label untouched
    v2 = client.post(f"/dashboards/{s}/view", json={}).json()["meta"]["config_version"]
    r2 = client.patch(f"/dashboards/{s}/config", json={
        "based_on_version": v2,
        "figures": {"upload_beds_beds": {"label": "Hospital beds (Upload)"}},
    })
    assert r2.status_code == 200, r2.text

    figs2 = client.get(f"/dashboards/{s}/figures").json()
    by_id2 = {f["id"]: f for f in figs2}
    assert by_id2["web_beds_beds"]["label"] == "Hospital beds (Web)"
    assert by_id2["upload_beds_beds"]["label"] == "Hospital beds (Upload)"


def test_keys_recorded_after_merge(db):
    s = new_survey()
    hmis(s)
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                    name="beds.csv", year="2019-2020", table_name="Beds")
    ds, _ = run.run_merge(db, {"survey_id": s, "connectors": ["hmis"], "upload_tables": [u.key]})
    meaning.record_table_fields(db, s, ds.id)

    row = db.query(DashColumnKeys).filter(DashColumnKeys.survey_id == s).one()
    assert row.keys.get("upload_beds_beds") == f"upload:{u.key}:beds"


def test_added_kpi_on_upload_figure(db):
    s = new_survey()
    census(s)
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]],
                    name="beds.csv", year="2019-2020", table_name="Old Beds")
    run.run_merge(db, {"survey_id": s, "connectors": ["census"], "upload_tables": [u.key]})

    kpi = DashKpi(
        survey_id=s, status="added", name="Beds per 1000",
        definition="Beds per 1,000 population", why="test",
        numerator="upload_old_beds_beds", numerator_key=f"upload:{u.key}:beds",
        numerator_label="Beds", denominator="total_population_census",
        denominator_key="total_population_census", denominator_label="Population",
        scale=1000, unit="per 1,000", direction="up", theme="Uploaded file",
    )
    db.add(kpi)
    db.commit()

    # Rename the uploaded table and merge again
    client.patch(f"/warehouse/upload/tables/{u.key}", json={"name": "New Beds"})
    run.run_merge(db, {"survey_id": s, "connectors": ["census"], "upload_tables": [u.key]})

    fields = meaning.table_fields(db, s)
    num, den = added_kpis.resolve(kpi, fields)
    assert num == "upload_new_beds_beds"
    assert den == "total_population_census"
