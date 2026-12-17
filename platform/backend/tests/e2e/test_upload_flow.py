"""File upload, end to end over HTTP: links → send → read → review → Save → Clean → master →
Merge → Dashboard. Every call is one the portal makes."""
import pytest

from app.models import UploadMaster, UploadRaw
from app.modules.merging import survey
from tests.e2e import flow
from tests.scraping.test_files import xlsx
from tests.web_warehouse.helpers import new_survey
from tests.web_warehouse.test_merge import GAYA, PATNA, census

BEDS = b"State,District,Year,Beds\nBihar,Patna,2019-2020,30\nBihar,Gaya,2019-2020,12\n"


def test_csv_from_upload_to_dashboard(client, db):
    s = new_survey()
    census(s)
    saved, merged = flow.upload_to_merge(client, {"beds.csv": BEDS}, s)
    assert merged["status"] == "succeeded", merged
    [item] = saved["result"]["items"]
    assert (item["rows"], item["values"], item["replaced"]) == (2, 2, False)

    tables = client.get("/warehouse/upload/tables", params={"survey_id": s}).json()
    assert [(t["mergeable"], t["file_name"]) for t in tables] == [(True, "beds.csv")]

    view = client.post(f"/dashboards/{s}/view", json={})
    assert view.status_code == 200, view.text
    meta = view.json()["meta"]
    assert "Uploaded file" in meta["sources"] and meta["files"] == ["beds.csv"]

    df = survey.load_dashboard(db, s)
    column = next(c for c in df.columns if c.startswith("upload_") and c.endswith("beds"))
    year = df[df.year == "2019-2020"]
    assert year[year.unique_id == PATNA][column].item() == 30
    assert year[year.unique_id == GAYA][column].item() == 12


def test_review_screen_describes_what_was_read(client):
    review = flow.upload(client, {"beds.csv": BEDS})
    assert review["status"] == "done"
    [file] = review["files"]
    assert file["name"] == "beds.csv"
    [table] = review["tables"]
    assert table["file_id"] == file["file_id"]
    proposal = table["signals"]["proposal"]
    assert proposal["needs"] == []
    assert {"place_column", "state_column", "year_column"} <= set(proposal["choices"])
    assert proposal["matched"] == proposal["total"] == 2


def test_rows_are_paged(client):
    review = flow.upload(client, {"beds.csv": BEDS})
    fid = review["tables"][0]["finding_id"]
    page = client.get(f"/uploads/{review['upload_id']}/findings/{fid}/rows",
                      params={"limit": 1, "offset": 1})
    assert page.status_code == 200, page.text
    assert page.json()["total"] == 2 and len(page.json()["rows"]) == 1
    assert page.json()["rows"][0]["District"] == "Gaya"


def test_workbook_sheets_and_a_csv_in_one_batch(client, db):
    book = xlsx({"Beds": [["District", "Beds"], ["Patna", 30], ["Gaya", 12]],
                 "Doctors": [["District", "Doctors"], ["Patna", 7], ["Gaya", 3]]})
    review = flow.upload(client, {"district_data.xlsx": book, "beds.csv": BEDS})
    assert len(review["tables"]) == 3
    assert {t["file_id"] for t in review["tables"]} == {f["file_id"] for f in review["files"]}
    s = new_survey()
    items = flow.proposal_items(review)
    for item, table in zip(items, review["tables"]):
        if "year" in table["signals"]["proposal"]["needs"]:       # the sheets say no year: the admin types one
            item["year"] = "2019-2020"
        item["name"] = f"table {table['finding_id'][:6]}"
    done = flow.save(client, review["upload_id"], s, items)
    assert done["status"] == "succeeded", done
    assert len(done["result"]["items"]) == 3
    assert client.get(f"/uploads/{review['upload_id']}").json()["status"] == "imported"


def test_original_file_is_served_back(client):
    review = flow.upload(client, {"beds.csv": BEDS})
    link = review["files"][0]["link"]
    got = client.get(link)
    assert got.status_code == 200 and got.content == BEDS


def test_a_corrected_file_replaces_the_earlier_one(client, db):
    """A file with a Year column has no single year: the same name + sheet is one table, so the
    corrected file replaces it whole (rows are not doubled)."""
    s = new_survey()
    census(s)
    flow.upload_to_merge(client, {"beds.csv": BEDS}, s)
    saved, _ = flow.upload_to_merge(client, {"beds.csv": BEDS.replace(b"30", b"31")}, s)
    assert saved["result"]["items"][0]["replaced"] is True
    db.expire_all()
    assert db.query(UploadRaw).filter_by(survey_id=s).count() == 2
    values = {m.district_name: m.value for m in db.query(UploadMaster).filter_by(survey_id=s)}
    assert values["Patna"] == 31


TWO_YEARS = (b"State,District,Year,Beds\nBihar,Patna,2018-2019,10\nBihar,Gaya,2018-2019,11\n"
             b"Bihar,Patna,2019-2020,20\nBihar,Gaya,2019-2020,21\n")


def master_values(db, s) -> dict:
    db.expire_all()
    return {(m.year, m.district_name): m.value for m in db.query(UploadMaster).filter_by(survey_id=s)}


def test_next_years_file_under_the_same_name_keeps_the_earlier_years(client, db):
    """Used to delete every earlier year: a file with a Year column now replaces only its own years."""
    s = new_survey()
    census(s)
    flow.upload_to_merge(client, {"beds.csv": TWO_YEARS}, s)
    later = b"State,District,Year,Beds\nBihar,Patna,2020-21,30\nBihar,Gaya,2020-21,31\n"
    saved, merged = flow.upload_to_merge(client, {"beds.csv": later}, s)
    item = saved["result"]["items"][0]
    assert item["replaced"] is True and item["kept_years"] == ["2018-2019", "2019-2020"]
    assert master_values(db, s) == {
        ("2018-2019", "Patna"): 10, ("2018-2019", "Gaya"): 11, ("2019-2020", "Patna"): 20,
        ("2019-2020", "Gaya"): 21, ("2020-2021", "Patna"): 30, ("2020-2021", "Gaya"): 31}
    assert merged["status"] == "succeeded"
    years = set(survey.load_dashboard(db, s)["year"].dropna())
    assert {"2018-2019", "2019-2020", "2020-2021"} <= years
    [table] = client.get("/warehouse/upload/tables", params={"survey_id": s}).json()
    assert table["file_name"] == "beds.csv"                          # still one table


def test_a_year_in_both_files_takes_the_new_values_written_either_way(client, db):
    """"2019-20" in the new file is the same year as "2019-2020" in the old one."""
    s = new_survey()
    census(s)
    flow.upload_to_merge(client, {"beds.csv": TWO_YEARS}, s)
    fixed = b"State,District,Year,Beds\nBihar,Patna,2019-20,25\nBihar,Gaya,2019-20,26\n"
    saved, _ = flow.upload_to_merge(client, {"beds.csv": fixed}, s)
    assert saved["result"]["items"][0]["kept_years"] == ["2018-2019"]
    assert master_values(db, s) == {("2018-2019", "Patna"): 10, ("2018-2019", "Gaya"): 11,
                                    ("2019-2020", "Patna"): 25, ("2019-2020", "Gaya"): 26}
    assert db.query(UploadRaw).filter_by(survey_id=s).count() == 4     # nothing doubled


def test_a_file_with_every_year_replaces_everything(client, db):
    s = new_survey()
    census(s)
    flow.upload_to_merge(client, {"beds.csv": TWO_YEARS}, s)
    saved, _ = flow.upload_to_merge(client, {"beds.csv": TWO_YEARS.replace(b",10\n", b",15\n")}, s)
    assert saved["result"]["items"][0]["kept_years"] == []
    assert master_values(db, s)[("2018-2019", "Patna")] == 15
    assert db.query(UploadRaw).filter_by(survey_id=s).count() == 4


def test_the_record_card_says_which_years_were_kept(client, db):
    from app.models import Dataset, UploadTable
    s = new_survey()
    census(s)
    flow.upload_to_merge(client, {"beds.csv": TWO_YEARS}, s)
    flow.upload_to_merge(client, {"beds.csv": b"State,District,Year,Beds\nBihar,Patna,2020-21,30\n"}, s)
    db.expire_all()
    card = db.get(Dataset, db.query(UploadTable).filter_by(survey_id=s).one().dataset_id)
    assert "kept earlier years not in this save: 2018-2019, 2019-2020" in card.notes


def test_one_year_per_file_a_correction_replaces_that_year_and_a_new_year_adds(client, db):
    s = new_survey()
    census(s)
    plain = b"District,Beds\nPatna,30\nGaya,12\n"
    for year, body, replaced in (("2019-2020", plain, False),
                                 ("2019-2020", plain.replace(b"30", b"31"), True),
                                 ("2020-2021", plain, False)):
        saved, _ = flow.upload_to_merge(client, {"beds.csv": body}, s, year=year, state_name="Bihar")
        assert saved["result"]["items"][0]["replaced"] is replaced, year
    db.expire_all()
    values = {(m.year, m.district_name): m.value for m in db.query(UploadMaster).filter_by(survey_id=s)}
    assert values == {("2019-2020", "Patna"): 31, ("2019-2020", "Gaya"): 12,
                      ("2020-2021", "Patna"): 30, ("2020-2021", "Gaya"): 12}


def test_a_missing_file_is_named_and_can_be_skipped(client):
    made = client.post("/uploads", json={"files": [{"name": "a.csv", "size": 5}, {"name": "b.csv", "size": 5}]})
    upload_id, links = made.json()["upload_id"], made.json()["files"]
    client.post(links[0]["upload"]["url"], files={"file": ("a.csv", BEDS)})
    blocked = client.post(f"/uploads/{upload_id}/start")
    assert blocked.status_code == 409 and "b.csv" in blocked.text
    skipped = client.post(f"/uploads/{upload_id}/start", json={"skip": [links[1]["file_id"]]})
    assert flow.job(client, skipped)["status"] == "succeeded"
    assert len(client.get(f"/uploads/{upload_id}").json()["tables"]) == 1


@pytest.mark.parametrize("body,status", [
    ({"files": [{"name": "photo.png", "size": 10}]}, 415),
    ({"files": [{"name": "x.csv", "size": 51 * 1024 * 1024}]}, 413),
    ({"files": []}, 422),
    ({"files": [{"name": "x.csv", "size": 1}, {"name": "x.csv", "size": 1}]}, 422),
])
def test_bad_requests_are_refused_before_anything_is_stored(client, body, status):
    assert client.post("/uploads", json=body).status_code == status


def test_a_table_without_a_year_needs_one_and_is_saved_once_given(client):
    review = flow.upload(client, {"b.csv": b"District,Beds\nPatna,30\nGaya,12\n"})
    proposal = review["tables"][0]["signals"]["proposal"]
    assert "year" in proposal["needs"]
    s = new_survey()
    bare = flow.proposal_items(review)
    refused = client.post(f"/uploads/{review['upload_id']}/import", json={"survey_id": s, "items": bare})
    assert refused.status_code == 422
    done = flow.save(client, review["upload_id"], s, [{**bare[0], "year": "2019-2020", "state_name": "Bihar"}])
    assert done["status"] == "succeeded", done


def test_saving_twice_is_a_conflict_and_a_saved_upload_cannot_be_deleted(client):
    review = flow.upload(client, {"beds.csv": BEDS})
    s = new_survey()
    items = flow.proposal_items(review)
    assert flow.save(client, review["upload_id"], s, items)["status"] == "succeeded"
    again = client.post(f"/uploads/{review['upload_id']}/import", json={"survey_id": s, "items": items})
    assert again.status_code == 409
    assert client.delete(f"/uploads/{review['upload_id']}").status_code == 409


def test_discarding_an_unsaved_upload(client):
    review = flow.upload(client, {"beds.csv": BEDS})
    assert client.delete(f"/uploads/{review['upload_id']}").status_code == 204
    assert client.get(f"/uploads/{review['upload_id']}").status_code == 404


def test_hindi_names_and_places_survive_the_trip(client, db):
    name = "जिला डेटा 2023.csv"
    s = new_survey()
    review = flow.upload(client, {name: BEDS})
    assert review["files"][0]["name"] == name
    saved = flow.save(client, review["upload_id"], s, flow.proposal_items(review, name="बिस्तर"))
    assert saved["status"] == "succeeded", saved
    [t] = client.get("/warehouse/upload/tables", params={"survey_id": s}).json()
    assert t["file_name"] == name and t["name"] == "बिस्तर"
