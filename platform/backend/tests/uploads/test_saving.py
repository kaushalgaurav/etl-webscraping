"""Save (upload_import): ticked tables become uploaded tables in upload_tables / upload_raw."""
import io

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.models import (Dataset, ScrapeFinding, ScrapeScan, UploadBatch, UploadFile, UploadFinding,
                        UploadRaw, UploadTable, WebRaw, WebTable)
from app.main import app
from app.modules.jobs import service as jobs_service
from app.modules.uploads import reading, service, storage
from tests.scraping.test_files import xlsx

client = TestClient(app)
SURVEY = 501
WORKBOOK = xlsx({"Beds": [["District", "Beds"], ["Patna", 10], ["Gaya", 12]],
                 "Doctors": [["District", "Doctors"], ["Patna", 3], ["Gaya", 4]]})
LONG = xlsx({"NFHS": [["District", "Indicator", "Value"],
                      ["Patna", "Anaemia", "50"], ["Patna", "Stunting", "30"],
                      ["Gaya", "Anaemia", "55"], ["Gaya", "", "1"]]})


@pytest.fixture(autouse=True)
def no_workers(monkeypatch):
    """Jobs are queued, then run here one at a time."""
    monkeypatch.setattr(jobs_service._executor, "submit", lambda *a, **k: None)


def read_upload(db, name="beds.xlsx", body=WORKBOOK) -> str:
    batch, rows = service.create_batch(db, [{"name": name, "size": len(body)}])
    storage.save_local(rows[0], io.BytesIO(body), 10_000_000)
    service.start(db, batch.key)
    reading.run_read(db, batch.key, lambda _m: None)
    return batch.key


def finding(db, upload_id, title) -> UploadFinding:
    batch = service.get_batch(db, upload_id)
    return db.query(UploadFinding).filter_by(batch_id=batch.id, title=title).one()


def beds_item(db, upload_id, name="beds.xlsx", **extra) -> dict:
    return {"finding_id": finding(db, upload_id, f"{name} - Beds").key, "place_column": "District",
            "state_name": "Bihar", "year": "2023-2024", **extra}


def save(upload_id, *items, expect=202) -> dict:
    answer = client.post(f"/uploads/{upload_id}/import",
                         json={"survey_id": SURVEY, "items": list(items)})
    assert answer.status_code == expect, answer.text
    if expect != 202:
        return answer.json()
    job = answer.json()
    assert job["job_type"] == "upload_import"
    jobs_service._run(job["id"], job["result"]["request"])
    done = client.get(f"/jobs/{job['id']}").json()
    assert done["status"] == "succeeded", done
    return done["result"]


def test_save_writes_upload_tables_raw_and_card(db):
    upload_id = read_upload(db)
    result = save(upload_id, beds_item(db, upload_id))
    item = result["items"][0]
    assert item["rows"] == 2 and item["values"] == 2 and item["replaced"] is False

    db.expire_all()
    table = db.query(UploadTable).filter_by(survey_id=SURVEY).one()
    file = db.get(UploadFile, table.file_id)
    assert item["upload_table_id"] == table.key
    assert file.name == "beds.xlsx" and file.local_path and table.file_name == "beds.xlsx"
    assert table.name == "beds.xlsx - Beds" and table.source_locator["sheet"] == "Beds"
    assert table.state_name == "Bihar" and table.year == "2023-2024"
    raw = db.query(UploadRaw).filter_by(upload_table_id=table.id).order_by(UploadRaw.row_number).all()
    assert [(r.place_text, r.column_name, r.value_text, r.state_text, r.year_text) for r in raw] == [
        ("Patna", "Beds", "10", "Bihar", "2023-2024"), ("Gaya", "Beds", "12", "Bihar", "2023-2024")]

    card = db.get(Dataset, table.dataset_id)
    assert card.table_name == "upload_raw" and card.connector == "upload_file"
    assert card.stage == "raw" and card.survey_id == SURVEY
    assert card.source_ref == "upload:beds.xlsx [sheet=Beds]"
    assert card.notes.startswith(f"Upload {upload_id}, file beds.xlsx, finding ")
    rows = client.get(f"/datasets/{card.id}/rows").json()
    assert {r["place_text"] for r in rows["rows"]} == {"Patna", "Gaya"}


def test_nothing_written_to_website_tables(db):
    before = [db.query(m).count() for m in (ScrapeScan, ScrapeFinding, WebTable, WebRaw)]
    upload_id = read_upload(db)
    save(upload_id, beds_item(db, upload_id))
    db.expire_all()
    assert [db.query(m).count() for m in (ScrapeScan, ScrapeFinding, WebTable, WebRaw)] == before


def test_unticked_findings_and_staging_gone_batch_kept(db):
    upload_id = read_upload(db)
    save(upload_id, beds_item(db, upload_id))
    db.expire_all()
    batch = service.get_batch(db, upload_id)
    assert batch.status == "imported" and batch.expires_at is None
    left = db.query(UploadFinding).filter_by(batch_id=batch.id).all()
    assert [f.title for f in left] == ["beds.xlsx - Beds"]
    assert db.query(UploadFile).filter_by(batch_id=batch.id).count() == 1
    assert not (settings.upload_staging_dir / upload_id).exists()
    assert service.purge_expired(db) == 0


def test_same_file_sheet_year_replaces(db):
    first = read_upload(db)
    save(first, beds_item(db, first))
    db.expire_all()
    table = db.query(UploadTable).filter_by(survey_id=SURVEY).one()
    old_card, old_file = table.dataset_id, table.file_id

    second = read_upload(db)
    result = save(second, beds_item(db, second))
    assert result["items"][0]["replaced"] is True
    db.expire_all()
    again = db.query(UploadTable).filter_by(survey_id=SURVEY).one()
    assert again.id == table.id and again.file_id != old_file
    assert db.get(UploadFile, again.file_id).batch_id == service.get_batch(db, second).id
    assert db.get(Dataset, old_card) is None
    assert db.query(UploadRaw).filter_by(upload_table_id=table.id).count() == 2


def test_another_year_adds(db):
    first = read_upload(db)
    save(first, beds_item(db, first))
    second = read_upload(db)
    save(second, beds_item(db, second, year="2022-2023"))
    db.expire_all()
    assert db.query(UploadTable).filter_by(survey_id=SURVEY).count() == 2


def test_another_file_name_is_another_table(db):
    first = read_upload(db)
    save(first, beds_item(db, first))
    second = read_upload(db, name="beds_v2.xlsx")
    save(second, beds_item(db, second, name="beds_v2.xlsx"))
    db.expire_all()
    assert db.query(UploadTable).filter_by(survey_id=SURVEY).count() == 2


def test_cell_cap(db, monkeypatch):
    monkeypatch.setattr(settings, "upload_max_cells", 3)
    upload_id = read_upload(db)
    body = save(upload_id, beds_item(db, upload_id), expect=422)
    assert body["detail"] == "This table has 4 cells; keep fewer columns (the limit is 3)."
    db.expire_all()
    assert db.query(UploadTable).count() == 0
    assert service.get_batch(db, upload_id).status == "done"


def test_save_twice_409(db):
    """Review Focus 4: nothing is saved twice."""
    upload_id = read_upload(db)
    item = beds_item(db, upload_id)
    save(upload_id, item)
    assert client.post(f"/uploads/{upload_id}/import",
                       json={"survey_id": SURVEY, "items": [item]}).status_code == 409
    db.expire_all()
    assert db.query(UploadTable).count() == 1


def test_save_while_reading_409(db):
    """Review Focus 4: a Save while the files are still being read is refused."""
    upload_id = read_upload(db)
    item = beds_item(db, upload_id)
    batch = service.get_batch(db, upload_id)
    batch.status = "reading"
    db.commit()
    assert client.post(f"/uploads/{upload_id}/import",
                       json={"survey_id": SURVEY, "items": [item]}).status_code == 409


def test_unknown_state_and_missing_year_422(db):
    upload_id = read_upload(db)
    save(upload_id, beds_item(db, upload_id, state_name="Atlantis"), expect=422)
    save(upload_id, beds_item(db, upload_id, year=None), expect=422)
    doctors = {"finding_id": finding(db, upload_id, "beds.xlsx - Doctors").key}
    save(upload_id, doctors, doctors, expect=422)


def test_long_table_indicator_column(db):
    upload_id = read_upload(db, name="nfhs.xlsx", body=LONG)
    item = {"finding_id": finding(db, upload_id, "nfhs.xlsx - NFHS").key,
            "place_column": "District", "state_name": "Bihar", "year": "2019-2020",
            "indicator_column": "Indicator"}
    save(upload_id, item)
    db.expire_all()
    raw = db.query(UploadRaw).order_by(UploadRaw.row_number).all()
    assert [(r.place_text, r.column_name, r.value_text) for r in raw] == [
        ("Patna", "Anaemia", "50"), ("Patna", "Stunting", "30"), ("Gaya", "Anaemia", "55")]


def test_a_failed_save_keeps_what_was_saved(db, monkeypatch):
    upload_id = read_upload(db)
    from app.modules.uploads import saving

    real = saving._save_one
    calls = []

    def second_fails(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("disk full")
        return real(*args, **kwargs)

    monkeypatch.setattr(saving, "_save_one", second_fails)
    doctors = {"finding_id": finding(db, upload_id, "beds.xlsx - Doctors").key,
               "place_column": "District", "state_name": "Bihar", "year": "2023-2024"}
    saving.claim_for_import(db, upload_id, [beds_item(db, upload_id), doctors])
    with pytest.raises(RuntimeError):
        saving.run_import(db, upload_id, SURVEY, [beds_item(db, upload_id), doctors], lambda _m: None)
    db.expire_all()
    batch = service.get_batch(db, upload_id)
    # the rest can still be saved during the usual hold; then purge trims what wasn't (2026-12-16)
    assert batch.status == "done" and batch.expires_at is not None
    assert db.query(UploadTable).count() == 1


def test_a_partly_saved_batch_is_trimmed_after_its_hold(db, monkeypatch):
    from datetime import timedelta

    from app.models.common import utcnow
    from app.modules.scraping import store
    from app.modules.uploads import saving

    upload_id = read_upload(db)
    real = saving._save_one
    calls = []

    def second_fails(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("disk full")
        return real(*args, **kwargs)

    monkeypatch.setattr(saving, "_save_one", second_fails)
    doctors = {"finding_id": finding(db, upload_id, "beds.xlsx - Doctors").key,
               "place_column": "District", "state_name": "Bihar", "year": "2023-2024"}
    saving.claim_for_import(db, upload_id, [beds_item(db, upload_id), doctors])
    with pytest.raises(RuntimeError):
        saving.run_import(db, upload_id, SURVEY, [beds_item(db, upload_id), doctors], lambda _m: None)
    db.expire_all()
    batch = service.get_batch(db, upload_id)
    batch.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    assert service.purge_expired(db) == 0           # kept: a saved table came from it
    db.expire_all()
    batch = service.get_batch(db, upload_id)
    assert batch.expires_at is None and batch.status == "imported"
    left = db.query(UploadFinding).filter_by(batch_id=batch.id).all()
    assert len(left) == 1 and left[0].imported_table_id is not None
    assert db.query(UploadFile).filter_by(batch_id=batch.id).count() == 1
    assert not store.scan_dir(upload_id, settings.upload_staging_dir).exists()


def test_restart_mid_save_returns_the_batch(db):
    upload_id = read_upload(db)
    batch = service.get_batch(db, upload_id)
    batch.status = "importing"
    db.commit()
    assert service.reap_interrupted(db) == 1
    db.expire_all()
    assert service.get_batch(db, upload_id).status == "done"
    assert db.query(UploadBatch).count() == 1


def test_a_failed_replace_keeps_the_old_table(db, monkeypatch):
    """Final review 1: a re-Save that fails part-way leaves the earlier table whole, and the
    failed batch can still expire without breaking new uploads."""
    from datetime import timedelta

    from app.models.common import utcnow
    from app.modules.uploads import saving

    first = read_upload(db)
    save(first, beds_item(db, first))
    db.expire_all()
    table = db.query(UploadTable).filter_by(survey_id=SURVEY).one()
    good_file, good_card = table.file_id, table.dataset_id

    second = read_upload(db)
    item = beds_item(db, second)

    def no_room(*_args, **_kwargs):
        raise MemoryError("no room")

    monkeypatch.setattr(saving, "bulk_insert", no_room)
    saving.claim_for_import(db, second, [item])
    with pytest.raises(MemoryError):
        saving.run_import(db, second, SURVEY, [item], lambda _m: None)
    monkeypatch.undo()

    db.expire_all()
    table = db.get(UploadTable, table.id)
    assert table.file_id == good_file and table.dataset_id == good_card
    assert db.query(UploadRaw).filter_by(upload_table_id=table.id).count() == 2
    assert db.get(Dataset, good_card) is not None

    batch = service.get_batch(db, second)
    assert batch.status == "done"
    batch.expires_at = utcnow() - timedelta(minutes=1)
    db.commit()
    assert service.purge_expired(db) == 1
    assert client.post("/uploads", json={"files": [{"name": "c.csv", "size": 5}]}).status_code == 201


def test_a_batch_a_table_points_at_is_never_purged(db):
    """Belt and braces: a saved table's file keeps its batch, whatever the findings say."""
    from datetime import timedelta

    from app.models.common import utcnow

    upload_id = read_upload(db)
    save(upload_id, beds_item(db, upload_id))
    db.expire_all()
    batch = service.get_batch(db, upload_id)
    db.query(UploadFinding).filter_by(batch_id=batch.id).update({UploadFinding.imported_table_id: None})
    batch.status, batch.expires_at = "done", utcnow() - timedelta(minutes=1)
    db.commit()
    assert service.has_saved_tables(db, batch)
    assert service.purge_expired(db) == 0


# ---- 2026-12-16 (branch review): a generic file name is not the same table for another state ----

UP_BOOK = xlsx({"Beds": [["District", "Beds"], ["Lucknow", 30], ["Agra", 20]],
                "Doctors": [["District", "Doctors"], ["Lucknow", 9], ["Agra", 8]]})


def test_another_states_file_under_the_same_name_is_another_table(db):
    first = read_upload(db)
    save(first, beds_item(db, first))
    second = read_upload(db, body=UP_BOOK)
    result = save(second, beds_item(db, second, state_name="Uttar Pradesh"))
    assert result["items"][0]["replaced"] is False
    db.expire_all()
    tables = db.query(UploadTable).filter_by(survey_id=SURVEY).all()
    assert sorted(t.state_name for t in tables) == ["Bihar", "Uttar Pradesh"]
    assert all(db.query(UploadRaw).filter_by(upload_table_id=t.id).count() == 2 for t in tables)


def test_state_column_files_of_different_states_are_different_tables(db):
    bihar = xlsx({"Beds": [["State", "District", "Beds"], ["Bihar", "Patna", 10], ["Bihar", "Gaya", 12]]})
    up = xlsx({"Beds": [["State", "District", "Beds"], ["Uttar Pradesh", "Lucknow", 30],
                        ["Uttar Pradesh", "Agra", 20]]})
    for body in (bihar, up):
        upload = read_upload(db, name="data.xlsx", body=body)
        save(upload, {"finding_id": finding(db, upload, "data.xlsx - Beds").key, "place_column": "District",
                      "state_column": "State", "year": "2023-2024"})
    db.expire_all()
    assert db.query(UploadTable).filter_by(survey_id=SURVEY).count() == 2
    # the same state again still replaces
    upload = read_upload(db, name="data.xlsx", body=bihar)
    result = save(upload, {"finding_id": finding(db, upload, "data.xlsx - Beds").key, "place_column": "District",
                           "state_column": "State", "year": "2023-2024"})
    assert result["items"][0]["replaced"] is True
