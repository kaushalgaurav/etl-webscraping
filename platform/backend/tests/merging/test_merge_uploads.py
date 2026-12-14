"""Tests for merging uploaded tables as upload_<table>_<indicator> figures."""
import io

import pandas as pd
import pytest
from pydantic import ValidationError
from sqlalchemy import inspect, text

from app.db.session import engine
from app.models import UploadTable
from app.modules.merging import run, survey
from app.modules.merging.schemas import MergeRequest
from app.modules.upload_warehouse import service as upload_service
from app.modules.uploads import reading, saving, service, storage
from app.modules.web_warehouse import service as web_service
from tests.web_warehouse.helpers import new_survey, saved_table
from tests.web_warehouse.test_merge import GAYA, PATNA, census, hmis

COL = "upload_beds_beds"


def save_upload(db, survey_id: int, header: list[str], rows: list[list[str]],
                name: str = "beds.csv", year: str = "2019-2020",
                table_name: str | None = None) -> UploadTable:
    if name.lower().endswith((".xlsx", ".xls")):
        buf = io.BytesIO()
        pd.DataFrame(rows, columns=header).to_excel(buf, index=False)
        body = buf.getvalue()
    else:
        body = "\n".join(",".join(f'"{c}"' for c in r) for r in [header, *rows]).encode()
    batch, files = service.create_batch(db, [{"name": name, "size": len(body)}])
    storage.save_local(files[0], io.BytesIO(body), 10_000_000)
    service.start(db, batch.key)
    reading.run_read(db, batch.key, lambda _m: None)
    finding = service.manifest(db, batch.key)["tables"][0]
    items = [{"finding_id": finding["finding_id"], "place_column": header[0],
              "state_name": "Bihar", "year": year}]
    if table_name:
        items[0]["name"] = table_name
    saving.claim_for_import(db, batch.key, items)
    result = saving.run_import(db, batch.key, survey_id, items)
    db.expire_all()
    t = db.query(UploadTable).filter(
        UploadTable.external_id == service.parse_key(result["items"][0]["upload_table_id"])).one()
    upload_service.build_clean(db, survey_id=survey_id, table=t.key)
    upload_service.build_master(db, survey_id=survey_id, table=t.key)
    return t


def test_census_plus_upload_merges(db):
    s = new_survey()
    census(s)
    t = save_upload(db, s, ["District", "Beds"], [["Patna", "5"], ["Gaya", "7"]], table_name="beds")
    run.run_merge(db, {"survey_id": s, "connectors": ["census"], "upload_tables": [t.key]})
    df = survey.load_dashboard(db, s)
    assert COL in df.columns
    assert df[df.unique_id == PATNA][COL].item() == 5
    assert df[df.unique_id == GAYA]["total_population_census"].item() == 50.0
    assert set(df["year"].dropna()) == {"2019-2020"}


def test_two_uploaded_tables_merge(db):
    s = new_survey()
    t1 = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]], name="beds.csv", table_name="beds")
    t2 = save_upload(db, s, ["District", "Doctors"], [["Patna", "12"]], name="doctors.csv", table_name="doctors")
    run.run_merge(db, {"survey_id": s, "connectors": [], "upload_tables": [t1.key, t2.key]})
    df = survey.load_dashboard(db, s)
    row = df[df.unique_id == PATNA]
    assert row["upload_beds_beds"].item() == 5
    assert row["upload_doctors_doctors"].item() == 12


def test_one_uploaded_table_alone_refused(db):
    s = new_survey()
    t = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]])
    with pytest.raises(run.MergeRequestError) as exc:
        run.run_merge(db, {"survey_id": s, "connectors": [], "upload_tables": [t.key]})
    assert "1 uploaded table name(s) ticked" in str(exc.value)


def test_web_and_upload_same_name(db):
    """Review Focus 4: Website and uploaded table with the same name -> distinct columns."""
    s = new_survey()
    w = saved_table(db, s, ["District", "Beds"], [["Patna", "10"]], name="beds", year="2019-2020")
    web_service.build_clean(db, survey_id=s, table=w.key)
    web_service.build_master(db, survey_id=s, table=w.key)
    u = save_upload(db, s, ["District", "Beds"], [["Patna", "25"]],
                    name="beds.csv", year="2019-2020", table_name="beds")

    run.run_merge(db, {"survey_id": s, "connectors": [],
                       "web_tables": [w.key], "upload_tables": [u.key]})
    df = survey.load_dashboard(db, s)
    assert "web_beds_beds" in df.columns
    assert "upload_beds_beds" in df.columns
    assert df["web_beds_beds"].item() == 10
    assert df["upload_beds_beds"].item() == 25


def test_upload_only_districts_have_places(db):
    s = new_survey()
    hmis(s)
    u = save_upload(db, s, ["District", "Beds"], [["Gaya", "4"]], year="2020-2021")
    run.run_merge(db, {"survey_id": s, "connectors": ["hmis"], "upload_tables": [u.key]})
    df = survey.load_dashboard(db, s)
    gaya = df[df.unique_id == GAYA]
    assert gaya["upload_state_name"].item() == "Bihar"
    assert gaya["upload_district_name"].item() == "Gaya"


def test_upload_tables_need_survey():
    with pytest.raises(ValidationError, match="upload_tables needs survey_id."):
        MergeRequest(upload_tables=["x"])


def test_unknown_upload_table_refused(db):
    s = new_survey()
    hmis(s)
    with pytest.raises(run.MergeRequestError, match="Uploaded table 'x' is not part of survey"):
        run.run_merge(db, {"survey_id": s, "connectors": ["hmis"], "upload_tables": ["x"]})


def test_nothing_in_dashboard_state(db):
    s = new_survey()
    t1 = save_upload(db, s, ["District", "Beds"], [["Patna", "5"]], name="beds.csv")
    t2 = save_upload(db, s, ["District", "Doctors"], [["Patna", "12"]], name="doctors.csv")
    _, summary = run.run_merge(db, {"survey_id": s, "connectors": [],
                                    "upload_tables": [t1.key, t2.key]})
    assert summary["state_rows"] == 0
    with engine.connect() as conn:
        if inspect(conn).has_table("dashboard_state"):
            count = conn.execute(
                text("SELECT COUNT(*) FROM dashboard_state WHERE survey_id = :s"), {"s": s}
            ).scalar()
            assert count == 0
