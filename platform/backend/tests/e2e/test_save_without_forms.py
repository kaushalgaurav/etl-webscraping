"""Save without forms, end to end: the portal reads what the table says about itself (place, state,
year, merged cells, years in headings) and Save sends those choices with nothing typed.
Same tests for a file upload and for a Website search."""
import pytest

from app.models import UploadMaster, UploadRaw, WebMaster, WebRaw
from tests.e2e import flow
from tests.scraping import helpers
from tests.scraping.test_files import xlsx
from tests.web_warehouse.helpers import new_survey
from tests.web_warehouse.test_merge import census

# State and Year printed once at the top of their block; the rest of the block is empty.
MERGED = (b"State,District,Year,Cases\nBihar,Patna,2023,5\n,Gaya,,6\n,Nalanda,,6\n"
          b",Patna,2024,7\n,Gaya,,8\n,Nalanda,,9\n")
HEADINGS = b"District,2019-20,2020-21\nPatna,5,6\nGaya,7,8\n"
PLACES = {(d, y) for d in ("Patna", "Gaya", "Nalanda") for y in ("2023", "2024")}


def upload_save_ready(client, db, files, survey_id, **overrides):
    review = flow.upload(client, files)
    saved = flow.save(client, review["upload_id"], survey_id, flow.proposal_items(review, **overrides))
    assert saved["status"] == "succeeded", saved
    for item in saved["result"]["items"]:
        flow.make_ready(client, survey_id, "upload", item["upload_table_id"])
    db.expire_all()
    return review, saved


# --- files -------------------------------------------------------------------------------------

def test_merged_state_and_year_cells_reach_every_row(client, db):
    s = new_survey()
    review, _ = upload_save_ready(client, db, {"m.csv": MERGED}, s)
    proposal = review["tables"][0]["signals"]["proposal"]
    assert proposal["needs"] == [] and proposal["choices"]["fill_merged"]["value"] == ["state", "year"]
    assert proposal["fill"]                                    # the portal can say what was filled
    raws = db.query(UploadRaw).filter_by(survey_id=s).all()
    assert len(raws) == 6 and all(r.state_text == "Bihar" and r.year_text for r in raws)
    assert {(m.district_name, m.year) for m in db.query(UploadMaster).filter_by(survey_id=s)} == PLACES


def test_years_in_column_headings_become_one_row_per_year(client, db):
    s = new_survey()
    review, _ = upload_save_ready(client, db, {"h.csv": HEADINGS}, s)
    proposal = review["tables"][0]["signals"]["proposal"]
    assert proposal["choices"]["years_in_headings"]["value"] is True
    assert proposal["years"] == ["2019-2020", "2020-2021"]
    got = {(m.district_name, m.year): m.value for m in db.query(UploadMaster).filter_by(survey_id=s)}
    assert got == {("Patna", "2019-2020"): 5, ("Patna", "2020-2021"): 6,
                   ("Gaya", "2019-2020"): 7, ("Gaya", "2020-2021"): 8}


def test_state_and_year_read_from_the_sheet_title(client, db):
    book = xlsx({"Beds Bihar 2019-20": [["District", "Beds"], ["Patna", 30], ["Gaya", 12]]})
    s = new_survey()
    review, _ = upload_save_ready(client, db, {"t.xlsx": book}, s)
    choices = review["tables"][0]["signals"]["proposal"]["choices"]
    assert choices["year"]["value"] == "2019-2020" and choices["state_name"]["value"] == "Bihar"
    assert {m.year for m in db.query(UploadMaster).filter_by(survey_id=s)} == {"2019-2020"}


def test_every_choice_says_how_it_was_made(client):
    review = flow.upload(client, {"m.csv": MERGED})
    for field, choice in review["tables"][0]["signals"]["proposal"]["choices"].items():
        assert choice["how"] in ("rule", "assistant") and choice["evidence"], field


def test_same_district_name_in_two_states_stays_apart(client, db):
    """Aurangabad is in Bihar and in Maharashtra: the state column decides which."""
    body = b"State,District,Year,Beds\nBihar,Aurangabad,2019-2020,10\nMaharashtra,Aurangabad,2019-2020,99\n"
    s = new_survey()
    upload_save_ready(client, db, {"a.csv": body}, s)
    rows = db.query(UploadMaster).filter_by(survey_id=s).all()
    assert len(rows) == 2 and len({m.unique_id for m in rows}) == 2
    assert {m.value for m in rows} == {10, 99}


def test_a_table_that_is_not_about_places_is_marked_skip_and_never_merges(client, db):
    review = flow.upload(client, {"n.csv": b"Name,Score\nfoo,1\nbar,2\nbaz,3\n"})
    [table] = review["tables"]
    proposal = table["signals"]["proposal"]
    assert (proposal["matched"], proposal["total"]) == (0, 3) and table["suggested"] == "skip"
    assert "0 of 3 places" in proposal["choices"]["place_column"]["evidence"]
    s = new_survey()
    refused = client.post(f"/uploads/{review['upload_id']}/import",
                          json={"survey_id": s, "items": flow.proposal_items(review)})
    assert refused.status_code == 422                          # no year, no state: nothing is guessed
    assert db.query(UploadRaw).filter_by(survey_id=s).count() == 0
    assert client.get(f"/uploads/{review['upload_id']}").json()["status"] == "done"   # still open to Save
    # Forced through by an admin, it saves but no row is a place, so Merge is not offered.
    saved = flow.save(client, review["upload_id"], s,
                      flow.proposal_items(review, year="2020", state_name="Bihar"))
    assert saved["status"] == "succeeded"
    key = saved["result"]["items"][0]["upload_table_id"]
    flow.make_ready(client, s, "upload", key)
    assert db.query(UploadMaster).filter_by(survey_id=s).count() == 0
    [listed] = client.get("/warehouse/upload/tables", params={"survey_id": s}).json()
    assert listed["mergeable"] is False and listed["reason"]


def test_a_heading_that_is_not_a_year_is_refused(client):
    review = flow.upload(client, {"h.csv": b"District,Beds,Doctors\nPatna,5,6\nGaya,7,8\n"})
    s = new_survey()
    bad = flow.proposal_items(review, years_in_headings=True, state_name="Bihar")
    answer = client.post(f"/uploads/{review['upload_id']}/import", json={"survey_id": s, "items": bad})
    assert answer.status_code == 422


def test_the_admin_can_overrule_a_proposal(client, db):
    s = new_survey()
    review = flow.upload(client, {"m.csv": MERGED})
    items = flow.proposal_items(review)
    items[0].pop("fill_merged")                       # untick "fill merged cells"
    saved = flow.save(client, review["upload_id"], s, items)
    assert saved["status"] == "succeeded", saved
    raws = db.query(UploadRaw).filter_by(survey_id=s).all()
    assert any(not r.year_text for r in raws)         # blank cells stay blank when not filled


# --- websites ----------------------------------------------------------------------------------

def website_scan(db, httpserver, loopback_ok, *, html: str, files: dict[str, bytes] | None = None):
    helpers.serve(httpserver)
    links = "".join(f'<a href="/files/{n}">{n}</a>' for n in (files or {}))
    httpserver.expect_request("/stats").respond_with_data(helpers.page(html, links, helpers.ARTICLE),
                                                          content_type="text/html")
    for name, body in (files or {}).items():
        httpserver.expect_request(f"/files/{name}").respond_with_data(body, content_type="text/csv")
    return helpers.run(db, httpserver.url_for("/stats"), loopback_ok)


def save_website(client, db, scan, survey_id, **overrides):
    manifest = client.get(f"/scrape/scans/{scan.key}")
    assert manifest.status_code == 200, manifest.text
    review = manifest.json()
    review["tables"] = [t for t in review["tables"] if t["kind"] in ("file_table", "html_table")
                        and (t.get("signals") or {}).get("proposal")]
    items = flow.proposal_items(review, **overrides)
    done = flow.job(client, client.post(f"/scrape/scans/{scan.key}/import",
                                        json={"survey_id": survey_id, "items": items}))
    assert done["status"] == "succeeded", done
    for item in done["result"]["items"]:
        flow.make_ready(client, survey_id, "web", item["web_table_id"])
    db.expire_all()
    return review, done


def test_website_csv_merged_cells_and_years_save_with_no_form(client, db, httpserver, loopback_ok):
    scan = website_scan(db, httpserver, loopback_ok, html="", files={"m.csv": MERGED})
    s = new_survey()
    review, _ = save_website(client, db, scan, s)
    assert review["tables"][0]["signals"]["proposal"]["needs"] == []
    assert {(m.district_name, m.year) for m in db.query(WebMaster).filter_by(survey_id=s)} == PLACES
    assert all(r.state_text == "Bihar" for r in db.query(WebRaw).filter_by(survey_id=s))


def test_website_years_in_headings(client, db, httpserver, loopback_ok):
    scan = website_scan(db, httpserver, loopback_ok, html="", files={"h.csv": HEADINGS})
    s = new_survey()
    save_website(client, db, scan, s, state_name="Bihar")
    got = {(m.district_name, m.year): m.value for m in db.query(WebMaster).filter_by(survey_id=s)}
    assert got == {("Patna", "2019-2020"): 5, ("Patna", "2020-2021"): 6,
                   ("Gaya", "2019-2020"): 7, ("Gaya", "2020-2021"): 8}


def test_website_html_table_with_a_title_year_and_state(client, db, httpserver, loopback_ok):
    rows = "".join(f"<tr><td>{d}</td><td>{v}</td></tr>" for d, v in
                   (("Patna", 30), ("Gaya", 12), ("Nalanda", 8), ("Bhagalpur", 9), ("Darbhanga", 4)))
    html = ("<h3>Hospital beds in Bihar 2019-20</h3><table><tr><th>District</th><th>Beds</th></tr>"
            f"{rows}</table>")
    scan = website_scan(db, httpserver, loopback_ok, html=html)
    s = new_survey()
    census(s)
    review, done = save_website(client, db, scan, s)
    choices = review["tables"][0]["signals"]["proposal"]["choices"]
    assert choices["year"]["value"] == "2019-2020" and choices["state_name"]["value"] == "Bihar"
    merged = flow.merge(client, s, connectors=["census"], web_tables=[done["result"]["items"][0]["web_table_id"]])
    assert merged["status"] == "succeeded", merged
    view = client.post(f"/dashboards/{s}/view", json={})
    assert view.status_code == 200, view.text
    assert "Website" in view.json()["meta"]["sources"]


def test_saving_a_website_table_again_replaces_that_year(client, db, httpserver, loopback_ok):
    body = b"District,Beds\nPatna,30\nGaya,12\n"
    scan = website_scan(db, httpserver, loopback_ok, html="", files={"b.csv": body})
    s = new_survey()
    save_website(client, db, scan, s, year="2019-2020", state_name="Bihar")
    httpserver.clear()                                  # the test server keeps the first answer per path
    scan2 = website_scan(db, httpserver, loopback_ok, html="", files={"b.csv": body.replace(b"30", b"31")})
    _, done = save_website(client, db, scan2, s, year="2019-2020", state_name="Bihar")
    assert done["result"]["items"][0]["replaced"] is True
    assert {m.value for m in db.query(WebMaster).filter_by(survey_id=s)} == {31, 12}


def test_website_page_showing_only_the_latest_year_keeps_the_earlier_years(client, db, httpserver, loopback_ok):
    """A page that shows one year at a time, saved again next year: the earlier year stays."""
    first = b"State,District,Year,Beds\nBihar,Patna,2019-2020,30\nBihar,Gaya,2019-2020,12\n"
    scan = website_scan(db, httpserver, loopback_ok, html="", files={"b.csv": first})
    s = new_survey()
    save_website(client, db, scan, s)
    httpserver.clear()
    scan2 = website_scan(db, httpserver, loopback_ok, html="",
                         files={"b.csv": first.replace(b"2019-2020", b"2020-2021").replace(b"30", b"35")})
    _, done = save_website(client, db, scan2, s)
    item = done["result"]["items"][0]
    assert item["replaced"] is True and item["kept_years"] == ["2019-2020"]
    got = {(m.year, m.district_name): m.value for m in db.query(WebMaster).filter_by(survey_id=s)}
    assert got == {("2019-2020", "Patna"): 30, ("2019-2020", "Gaya"): 12,
                   ("2020-2021", "Patna"): 35, ("2020-2021", "Gaya"): 12}
