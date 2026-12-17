"""The reading job (upload_read): each file read one at a time with the Website reader."""
import io

import pytest

from app.core.config import settings
from app.models import UploadFile, UploadFinding
from app.modules.scraping import files as reader
from app.modules.scraping.fetcher import Deadline
from app.modules.uploads import reading, service, storage
from tests.scraping.helpers import district_csv
from tests.scraping.test_files import docx_bytes, pdf_scanned, pdf_with_table, xlsx, zipped

WORKBOOK = xlsx({"Beds": [["District", "Beds"], ["Patna", 10], ["Gaya", 12]],
                 "Doctors": [["District", "Doctors"], ["Patna", 3], ["Gaya", 4]]})
HTML_XLS = (b"<html><body><table><tr><th>District</th><th>Beds</th></tr>"
            b"<tr><td>Patna</td><td>10</td></tr><tr><td>Gaya</td><td>12</td></tr></table></body></html>")
CP1252_CSV = "District,Beds\nGhazipur,10\nCaf\xe9 Town,12\n".encode("cp1252")


def uploaded(db, *named_files: tuple[str, bytes]) -> str:
    """An upload whose files arrived and was started: what the job is handed."""
    batch, rows = service.create_batch(db, [{"name": n, "size": len(b)} for n, b in named_files])
    for row, (_, body) in zip(rows, named_files):
        storage.save_local(row, io.BytesIO(body), 10_000_000)
    service.start(db, batch.key)
    return batch.key


def read(db, *named_files: tuple[str, bytes]) -> str:
    upload_id = uploaded(db, *named_files)
    reading.run_read(db, upload_id, lambda _message: None)
    db.expire_all()
    return upload_id


def findings(db, upload_id, kind=None) -> list[UploadFinding]:
    batch = service.get_batch(db, upload_id)
    query = db.query(UploadFinding).filter(UploadFinding.batch_id == batch.id)
    if kind:
        query = query.filter(UploadFinding.kind == kind)
    return query.order_by(UploadFinding.position).all()


def file_named(db, upload_id, name) -> UploadFile:
    batch = service.get_batch(db, upload_id)
    return db.query(UploadFile).filter_by(batch_id=batch.id, name=name).one()


def test_two_sheet_workbook_gives_two_tables(db):
    upload_id = read(db, ("beds.xlsx", WORKBOOK))
    tables = findings(db, upload_id, "file_table")
    assert [t.title for t in tables] == ["beds.xlsx - Beds", "beds.xlsx - Doctors"]
    assert [t.locator["sheet"] for t in tables] == ["Beds", "Doctors"]
    assert all(t.rows == 2 and t.columns == 2 and t.suggested for t in tables)
    assert tables[0].file_id == file_named(db, upload_id, "beds.xlsx").id
    batch = service.get_batch(db, upload_id)
    assert batch.status == "done" and batch.finished_at and batch.expires_at
    assert batch.summary == {"tables": 2, "text": 0, "files": 1, "unreadable": 0, "blocked": 0}
    file = file_named(db, upload_id, "beds.xlsx")
    assert file.status == "read" and file.extracted.startswith("Excel, 2 sheets")


def test_rows_of_a_found_table(db):
    upload_id = read(db, ("beds.xlsx", WORKBOOK))
    beds = findings(db, upload_id, "file_table")[0]
    page = service.table_rows(db, upload_id, beds.key, 10, 0)
    assert page["total"] == 2 and page["columns"] == ["District", "Beds"]


def test_html_xls_and_cp1252_csv(db):
    upload_id = read(db, ("report.xls", HTML_XLS), ("old.csv", CP1252_CSV))
    tables = findings(db, upload_id, "file_table")
    assert len(tables) == 2
    old = next(t for t in tables if t.file_id == file_named(db, upload_id, "old.csv").id)
    assert old.preview[0][0] == "Ghazipur"


def test_pdf_with_table_and_scanned_pdf(db):
    upload_id = read(db, ("beds.pdf", pdf_with_table()), ("scan.pdf", pdf_scanned()))
    pdf = findings(db, upload_id, "pdf_table")
    assert len(pdf) == 1 and pdf[0].locator["page"] == 1
    assert len(findings(db, upload_id, "text")) == 1
    scanned = file_named(db, upload_id, "scan.pdf")
    assert scanned.status == "unreadable" and "scanned" in scanned.extracted
    assert "scanned" in scanned.flags
    assert service.get_batch(db, upload_id).status == "done"


def test_word_table_and_text(db):
    upload_id = read(db, ("report.docx", docx_bytes()))
    assert len(findings(db, upload_id, "docx_table")) == 1
    text = service.manifest(db, upload_id)["text"]
    assert len(text) == 1 and text[0]["characters"] > 0


def test_no_table_anywhere_is_blocked(db):
    upload_id = read(db, ("scan.pdf", pdf_scanned()))
    batch = service.get_batch(db, upload_id)
    assert batch.status == "done"
    assert [b["code"] for b in batch.blocked] == ["no_tables_in_file"]
    assert batch.blocked[0]["suggestion"] == ("A scanned PDF or a picture needs its text first; "
                                              "upload the spreadsheet if you have it.")


def test_zip_of_two_csvs(db):
    """Review Focus 3: each table of a ZIP is its own finding under the ZIP's file."""
    upload_id = read(db, ("both.zip", zipped({"a.csv": district_csv(),
                                              "sub/b.csv": district_csv()})))
    tables = findings(db, upload_id, "file_table")
    zip_file = file_named(db, upload_id, "both.zip")
    assert len(tables) == 2 and {t.file_id for t in tables} == {zip_file.id}
    assert sorted(t.locator["inner"] for t in tables) == ["a.csv", "sub/b.csv"]


def test_files_read_one_at_a_time(db, monkeypatch):
    calls = []
    real_bytes, real_read = storage.read_bytes, reader.read_file

    def read_bytes(file):
        calls.append("bytes")
        return real_bytes(file)

    def read_file(*args, **kwargs):
        calls.append("read")
        return real_read(*args, **kwargs)

    monkeypatch.setattr(storage, "read_bytes", read_bytes)
    monkeypatch.setattr(reader, "read_file", read_file)
    read(db, ("a.csv", district_csv()), ("b.xlsx", WORKBOOK), ("c.pdf", pdf_with_table()))
    assert calls == ["bytes", "read"] * 3


def test_no_file_bytes_on_the_server(db):
    upload_id = read(db, ("beds.xlsx", WORKBOOK), ("beds.pdf", pdf_with_table()))
    staged = [p for p in (settings.upload_staging_dir / upload_id).rglob("*") if p.is_file()]
    assert staged and {p.suffix for p in staged} <= {".parquet", ".txt"}


def test_time_runs_out(db, monkeypatch):
    class Clock:
        """Time is up once the first file has been fetched."""
        now = 0.0

        def __call__(self):
            return self.now

    clock = Clock()
    monkeypatch.setattr(reading, "Deadline", lambda seconds: Deadline(seconds, clock=clock))
    real_bytes = storage.read_bytes

    def read_bytes(file):
        clock.now = settings.upload_max_seconds + 1
        return real_bytes(file)

    monkeypatch.setattr(storage, "read_bytes", read_bytes)
    upload_id = read(db, ("a.csv", district_csv()), ("b.csv", district_csv()))
    second = file_named(db, upload_id, "b.csv")
    assert second.status == "unreadable" and second.extracted == "not read: time ran out"


def test_a_file_storage_cannot_give_is_unreadable(db, monkeypatch):
    real_bytes = storage.read_bytes

    def read_bytes(file):
        if file.name == "a.csv":
            raise storage.UploadStorageError("Could not read a.csv: gone")
        return real_bytes(file)

    monkeypatch.setattr(storage, "read_bytes", read_bytes)
    upload_id = read(db, ("a.csv", district_csv()), ("b.csv", district_csv()))
    assert file_named(db, upload_id, "a.csv").status == "unreadable"
    assert len(findings(db, upload_id, "file_table")) == 1


def test_skipped_file_is_not_read(db):
    batch, rows = service.create_batch(db, [{"name": "a.csv", "size": 5}, {"name": "b.csv", "size": 5}])
    storage.save_local(rows[0], io.BytesIO(district_csv()), 10_000_000)
    service.start(db, batch.key, skip=[rows[1].key])
    reading.run_read(db, batch.key, lambda _m: None)
    db.expire_all()
    assert file_named(db, batch.key, "b.csv").status == "skipped"
    assert len(findings(db, batch.key, "file_table")) == 1


def test_progress_names_each_file(db):
    said = []
    upload_id = uploaded(db, ("a.csv", district_csv()), ("b.csv", district_csv()))
    reading.run_read(db, upload_id, said.append)
    assert "Reading 1 of 2: a.csv" in said and "Reading 2 of 2: b.csv" in said


def test_restart_mid_read(db):
    """Review Focus 5: a restart fails the batch; a new upload can be made."""
    upload_id = uploaded(db, ("a.csv", district_csv()))
    assert service.reap_interrupted(db) == 1
    db.expire_all()
    batch = service.get_batch(db, upload_id)
    assert batch.status == "failed"
    assert batch.error == "The server restarted while reading; upload the files again."
    assert storage.stored_size(file_named(db, upload_id, "a.csv")) is not None
    new, _ = service.create_batch(db, [{"name": "a.csv", "size": 5}])
    assert new.status == "uploading"


def test_a_crash_fails_the_batch(db, monkeypatch):
    upload_id = uploaded(db, ("a.csv", district_csv()))
    monkeypatch.setattr(reading.staging, "judge", lambda tables: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        reading.run_read(db, upload_id, lambda _m: None)
    db.expire_all()
    batch = service.get_batch(db, upload_id)
    assert batch.status == "failed" and batch.error
