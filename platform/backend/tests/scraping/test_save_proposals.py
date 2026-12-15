import io

import pytest

from app.models import UploadMaster, UploadRaw, UploadTable, WebMaster, WebRaw, WebTable
from app.modules.scraping import importer, understand
from app.modules.scraping.service import ScanRequestError
from app.modules.upload_warehouse import service as upload_service
from app.modules.uploads import reading, saving, service, storage
from app.modules.web_warehouse import service as web_service
from tests.scraping import helpers
from tests.scraping.test_importer import csv_table, save
from tests.web_warehouse.helpers import new_survey

MALARIA = (b"State,District,Year,Cases\nBihar,Patna,2023,5\n,Gaya,,6\n,Nalanda,,6\n"
           b",Patna,2024,7\n,Gaya,,8\n,Nalanda,,9\n")


def read_upload(db, content: bytes, name="m.csv"):
    batch, files = service.create_batch(db, [{"name": name, "size": len(content)}])
    storage.save_local(files[0], io.BytesIO(content), 10_000_000)
    service.start(db, batch.key)
    reading.run_read(db, batch.key, lambda _m: None)
    return batch, service.manifest(db, batch.key)["tables"][0]


def save_upload(db, batch, table, survey, **extra):
    item = {"finding_id": table["finding_id"], "name": "Malaria", **extra}
    saving.claim_for_import(db, batch.key, [item])
    return saving.run_import(db, batch.key, survey, [item])["items"][0]


def test_save_with_fill_gives_every_row_its_year_and_state(db):
    s = new_survey()
    batch, table = read_upload(db, MALARIA)
    proposal = table["signals"]["proposal"]
    assert proposal["needs"] == [] and proposal["choices"]["fill_merged"]["value"] == ["state", "year"]
    saved = save_upload(db, batch, table, s, **understand.item_from(proposal))
    raws = db.query(UploadRaw).filter_by(survey_id=s).all()
    assert len(raws) == 6 and all(r.state_text == "Bihar" and r.year_text for r in raws)
    assert {r.year_text for r in raws} == {"2023", "2024"}
    upload_service.build_clean(db, survey_id=s, table=saved["upload_table_id"])
    upload_service.build_master(db, survey_id=s, table=saved["upload_table_id"])
    master = db.query(UploadMaster).filter_by(survey_id=s).all()
    assert {(m.district_name, m.year) for m in master} == {
        (d, y) for d in ("Patna", "Gaya", "Nalanda") for y in ("2023", "2024")}
    card = db.query(UploadTable).filter_by(survey_id=s).one()
    from app.models import Dataset
    assert "merged cells filled: state, year" in db.get(Dataset, card.dataset_id).notes


def test_save_years_in_headings(db, httpserver, loopback_ok):
    helpers.serve(httpserver)
    csv = b"District,2019-20,2020-21\nPatna,5,6\nGaya,7,8\n"
    httpserver.expect_request("/y").respond_with_data(
        helpers.page('<a href="/files/y.csv">CSV</a>', helpers.ARTICLE), content_type="text/html")
    httpserver.expect_request("/files/y.csv").respond_with_data(csv, content_type="text/csv")
    scan = helpers.run(db, httpserver.url_for("/y"), loopback_ok)
    finding = csv_table(db, scan)
    s = new_survey()
    proposal = finding.signals["proposal"]
    assert proposal["choices"]["years_in_headings"]["value"] is True
    item = {"finding_id": finding.key, "name": "Beds", "state_name": "Bihar",
            **understand.item_from(proposal)}
    save(db, scan, [item], s)
    table = db.query(WebTable).filter_by(survey_id=s).one()
    assert table.year_column == understand.YEAR_HEADINGS and table.year is None
    raws = db.query(WebRaw).filter_by(web_table_id=table.id).all()
    assert {r.column_name for r in raws} == {"Beds"} and {r.year_text for r in raws} == {"2019-2020", "2020-2021"}
    web_service.build_clean(db, survey_id=s)
    web_service.build_master(db, survey_id=s)
    got = {(m.district_name, m.year, m.value) for m in db.query(WebMaster).filter_by(survey_id=s)}
    assert got == {("Patna", "2019-2020", 5.0), ("Patna", "2020-2021", 6.0),
                   ("Gaya", "2019-2020", 7.0), ("Gaya", "2020-2021", 8.0)}


class F:
    column_names = ["State", "District", "Year", "Cases", "Name"]
    signals = {}
    kind = "file_table"


def test_fill_without_year_column_422():
    with pytest.raises(ScanRequestError, match="Filling merged cells needs the year column"):
        importer.check_item(F(), {"place_column": "District", "state_column": "State",
                                  "year": "2023", "fill_merged": ["year"]})


def test_fill_without_state_column_422():
    with pytest.raises(ScanRequestError, match="Filling merged cells needs the state column"):
        importer.check_item(F(), {"place_column": "District", "state_name": "Bihar",
                                  "year_column": "Year", "fill_merged": ["state"]})


def test_heading_not_a_year_422():
    with pytest.raises(ScanRequestError, match="'Cases'"):
        importer.check_item(F(), {"place_column": "District", "state_column": "State",
                                  "years_in_headings": True, "columns": ["Cases"]})


def test_years_in_headings_refuses_a_year():
    with pytest.raises(ScanRequestError):
        importer.check_item(F(), {"place_column": "District", "state_column": "State",
                                  "years_in_headings": True, "year": "2023"})


def test_plain_save_unchanged(db):
    s = new_survey()
    batch, table = read_upload(db, b"District,Beds\nPatna,5\nGaya,6\n")
    saved = save_upload(db, batch, table, s, place_column="District", state_name="Bihar",
                        year="2019-2020")
    assert saved["values"] == 2 and saved["rows"] == 2
    t = db.query(UploadTable).filter_by(survey_id=s).one()
    assert t.year == "2019-2020" and t.year_column is None
