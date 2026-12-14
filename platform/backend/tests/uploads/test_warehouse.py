"""/warehouse/upload: Clean, master, quality and the tables list, by the Website table code."""
import io

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import UploadMaster, UploadTable, WebMaster
from app.modules.jobs import service as jobs_service
from app.modules.upload_warehouse import service as upload_service
from app.modules.uploads import reading, saving, service, storage
from tests.web_warehouse.helpers import new_survey, saved_table

client = TestClient(app)
HEADER = ["District", "Beds", "Doctors"]
ROWS = [["Patna", "3,100", "12"], ["Gaya", "1250", "x"], ["Nowhere", "5", "1"],
        ["Total", "4355", "13"]]


@pytest.fixture(autouse=True)
def no_workers(monkeypatch):
    monkeypatch.setattr(jobs_service._executor, "submit", lambda *a, **k: None)


def saved_upload(db, survey: int, name="beds.csv", year="2019-2020") -> UploadTable:
    """The table uploaded as a CSV, read and saved through the real flow."""
    body = "\n".join(",".join(f'"{c}"' for c in row) for row in [HEADER, *ROWS]).encode()
    batch, files = service.create_batch(db, [{"name": name, "size": len(body)}])
    storage.save_local(files[0], io.BytesIO(body), 10_000_000)
    service.start(db, batch.key)
    reading.run_read(db, batch.key, lambda _m: None)
    finding = service.manifest(db, batch.key)["tables"][0]
    items = [{"finding_id": finding["finding_id"], "place_column": "District",
              "state_name": "Bihar", "year": year}]
    saving.claim_for_import(db, batch.key, items)
    result = saving.run_import(db, batch.key, survey, items)
    db.expire_all()
    return db.query(UploadTable).filter(
        UploadTable.external_id == service.parse_key(result["items"][0]["upload_table_id"])).one()


def clean_and_master(connector: str, survey: int, table_key: str) -> tuple[dict, dict]:
    clean = client.post(f"/warehouse/{connector}/clean?survey_id={survey}&table={table_key}")
    assert clean.status_code == 200, clean.text
    master = client.post(f"/warehouse/{connector}/master?survey_id={survey}&table={table_key}")
    assert master.status_code == 200, master.text
    return clean.json(), master.json()


def master_values(rows) -> list[tuple]:
    return sorted((r.unique_id, r.year, r.indicator, r.value) for r in rows)


def test_same_table_both_ways_gives_same_results(db):
    """Saved as a Website table and as an upload: same matching, master and score."""
    web_survey, upload_survey = new_survey(), new_survey()
    web = saved_table(db, web_survey, HEADER, ROWS, name="beds")
    upload = saved_upload(db, upload_survey)

    web_clean, _ = clean_and_master("web", web_survey, web.key)
    up_clean, up_master = clean_and_master("upload", upload_survey, upload.key)

    web_t, up_t = web_clean["tables"][0], up_clean["tables"][0]
    assert up_t["upload_table_id"] == upload.key and "web_table_id" not in up_t
    assert up_t["match_summary"] == web_t["match_summary"]
    assert {k: v for k, v in up_t["quality"].items() if k != "cleaned_at"} == \
        {k: v for k, v in web_t["quality"].items() if k != "cleaned_at"}
    assert up_master["tables"][0]["rows"] > 0
    db.expire_all()
    assert master_values(db.query(UploadMaster).filter_by(upload_table_id=upload.id)) == \
        master_values(db.query(WebMaster).filter_by(web_table_id=web.id))


def test_upload_tables_list(db):
    survey = new_survey()
    upload = saved_upload(db, survey)
    listed = client.get(f"/warehouse/upload/tables?survey_id={survey}").json()
    assert len(listed) == 1
    entry = listed[0]
    assert entry["upload_table_id"] == upload.key and entry["file_name"] == "beds.csv"
    assert entry["mergeable"] is False and entry["reason"] == "not cleaned"
    assert entry["rows"] == 4 and entry["values"] == 8
    original = client.get(entry["file_link"])
    assert original.status_code == 200 and original.content.startswith(b'"District"')

    clean_and_master("upload", survey, upload.key)
    entry = client.get(f"/warehouse/upload/tables?survey_id={survey}").json()[0]
    assert entry["mergeable"] is True and entry["reason"] is None and entry["status"] == "cleaned"
    assert entry["quality"]["after"] is not None


def test_quality_saved_with_upload_table_id(db):
    survey = new_survey()
    upload = saved_upload(db, survey)
    clean_and_master("upload", survey, upload.key)
    answer = client.get(f"/warehouse/upload/quality?survey_id={survey}&table={upload.key}").json()
    assert answer["connector"] == "upload"
    assert answer["latest"]["upload_table_id"] == upload.key
    assert client.get(f"/warehouse/upload/quality?survey_id={survey}&table=nope").status_code == 404


def test_rename(db):
    survey = new_survey()
    upload = saved_upload(db, survey)
    other = saved_upload(db, survey, name="doctors.csv")
    answer = client.patch(f"/warehouse/upload/tables/{upload.key}", json={"name": "Hospital beds"})
    assert answer.status_code == 200 and answer.json()["name"] == "Hospital beds"
    names = {t["name"] for t in client.get(f"/warehouse/upload/tables?survey_id={survey}").json()}
    assert "Hospital beds" in names
    taken = client.patch(f"/warehouse/upload/tables/{other.key}", json={"name": "hospital beds"})
    assert taken.status_code == 409
    assert client.patch("/warehouse/upload/tables/nope", json={"name": "x"}).status_code == 404


def test_rows_and_export(db, tmp_path):
    survey = new_survey()
    upload = saved_upload(db, survey)
    clean_and_master("upload", survey, upload.key)
    rows = client.get(f"/warehouse/upload/rows?layer=upload_master&survey_id={survey}").json()
    # Patna beds + doctors, Gaya beds ("x" doctors is no number; Nowhere and Total aren't districts)
    assert rows["total"] == 3 and {r["indicator"] for r in rows["rows"]} == {"beds", "doctors"}
    assert client.get(f"/warehouse/upload/rows?layer=web_master&survey_id={survey}").status_code == 400
    written = upload_service.export_layer(db, "upload_master", out_dir=tmp_path, survey_id=survey)
    assert written["rows"] == 3 and (tmp_path / f"upload_master__survey_{survey}.csv").is_file()
    summary = client.get(f"/warehouse/upload?survey_id={survey}").json()
    assert summary["tables"] == 1 and summary["upload_master"]["rows"] == 3


def test_table_param_still_refused_for_census():
    assert client.post("/warehouse/census/clean?table=x").status_code == 400


def test_web_tables_list_unchanged(db):
    survey = new_survey()
    saved_table(db, survey, HEADER, ROWS)
    entry = client.get(f"/warehouse/web/tables?survey_id={survey}").json()[0]
    assert set(entry) == {
        "web_table_id", "name", "page_url", "state_name", "state_column", "year", "year_column",
        "indicator_column", "status", "rows", "values", "match_summary", "mergeable", "reason",
        "kind", "levels", "indicators", "latest_as_of", "quality", "created_at", "updated_at"}


def test_unknown_table_names_its_kind(db):
    web = client.get("/warehouse/web/quality?survey_id=1&table=nope")
    assert web.status_code == 404 and web.json()["detail"] == "No such Website table."
    upload = client.get("/warehouse/upload/quality?survey_id=1&table=nope")
    assert upload.status_code == 404 and upload.json()["detail"] == "No such uploaded table."
