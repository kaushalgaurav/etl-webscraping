import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Table, TableStyle

from app.models import UploadTable
from app.modules.scraping import feeds, files
from app.modules.uploads import reading, saving, service, storage
from tests.web_warehouse.helpers import new_survey

URL = "https://x.gov.in/files/"
HEAD = ["State", "District", "Cases"]


def _grid(rows):
    t = Table(rows)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
    return t


def pdf(pages: list[list[list]], title="District wise Malaria Data", extra: dict | None = None) -> bytes:
    """One table per page; `extra` = {page number: another table's rows} printed under it."""
    buf = io.BytesIO()
    style = getSampleStyleSheet()["Normal"]
    story = []
    for n, rows in enumerate(pages, 1):
        if n == 1:
            story.append(Paragraph(title, style))
        story.append(_grid(rows))
        if extra and n in extra:
            story += [Paragraph("Other", style), _grid(extra[n])]
        if n < len(pages):
            story.append(PageBreak())
    SimpleDocTemplate(buf, pagesize=A4).build(story)
    return buf.getvalue()


def three_pages(n=3):
    heads = [HEAD, ["Sta te", "District", "Cases"], HEAD, HEAD]
    return [[heads[i], *[["Bihar", f"D{i}{j}", str(j)] for j in range(3)]] for i in range(n)]


def read(content, on_table=None):
    return files.read_file(content, "m.pdf", URL + "m.pdf", None, on_table=on_table)


def test_three_pages_one_table():
    out = read(pdf(three_pages()))
    assert len(out.tables) == 1
    t = out.tables[0]
    assert len(t.df) == 9 and t.title == "District wise Malaria Data"
    assert t.locator["joined"] is True and t.locator["pages"] == [1, 3]
    assert "page" not in t.locator and t.locator["headings"] == ["state", "district", "cases"]


def test_different_table_on_a_page_stays_apart():
    pages = three_pages(2)
    out = read(pdf(pages, extra={2: [["Name", "Total"], ["x", "1"]]}))
    assert len(out.tables) == 2
    assert len(out.tables[0].df) == 6 and list(out.tables[1].df.columns) == ["Name", "Total"]


def test_streaming_hands_over_joined_table():
    got = []
    read(pdf(three_pages()), on_table=got.append)
    assert len(got) == 1 and len(got[0].df) == 9


def test_repeated_heading_row_dropped():
    pages = three_pages(2)
    pages[1].insert(1, list(HEAD))
    assert len(read(pdf(pages)).tables[0].df) == 6


def test_unjoined_table_keeps_page_locator():
    t = read(pdf(three_pages(1))).tables[0]
    assert t.locator["page"] == 1 and "joined" not in t.locator


def upload_pdf(db, content, survey):
    batch, fl = service.create_batch(db, [{"name": "m.pdf", "size": len(content)}])
    storage.save_local(fl[0], io.BytesIO(content), 10_000_000)
    service.start(db, batch.key)
    reading.run_read(db, batch.key, lambda _m: None)
    tables = service.manifest(db, batch.key)["tables"]
    assert len(tables) == 1
    items = [{"finding_id": tables[0]["finding_id"], "place_column": "District",
              "state_column": "State", "year": "2019-2020", "name": "Malaria"}]
    saving.claim_for_import(db, batch.key, items)
    return saving.run_import(db, batch.key, survey, items)["items"][0]


def test_grown_file_replaces_earlier_save(db):
    s = new_survey()
    first = upload_pdf(db, pdf(three_pages(3)), s)
    assert not first.get("replaced")
    second = upload_pdf(db, pdf(three_pages(4)), s)
    assert second["replaced"] is True
    assert db.query(UploadTable).filter_by(survey_id=s).count() == 1


def test_old_page_locator_matches_joined():
    found = {"source": "file", "file_url": "u", "joined": True, "title": "t",
             "headings": ["a"], "pages": [1, 3]}
    assert feeds.locator_matches({"source": "file", "file_url": "u", "page": 2, "table_index": 0}, found)
    assert not feeds.locator_matches({"source": "file", "file_url": "u", "page": 5, "table_index": 0}, found)
    assert feeds.locator_matches(found, {**found, "pages": [1, 4]})


def test_year_in_a_merged_cell_is_not_lost():
    """A year printed once in a tall merged cell (no lines inside it) still reaches the Year column."""
    from reportlab.platypus import Table as T
    rows = [["Year", "State", "District", "Cases"],
            ["2000", "Bihar", "Patna", "1"], ["", "", "Gaya", "2"], ["", "", "Nalanda", "3"],
            ["2001", "Bihar", "Patna", "4"], ["", "", "Gaya", "5"], ["", "", "Nalanda", "6"]]
    t = T(rows)
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, colors.black),
                           ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.black),
                           ("LINEAFTER", (0, 0), (-1, -1), 0.5, colors.black),
                           ("GRID", (2, 0), (-1, -1), 0.5, colors.black), ("SPAN", (0, 1), (0, 3)), ("SPAN", (0, 4), (0, 6)),
                           ("SPAN", (1, 1), (1, 3)), ("SPAN", (1, 4), (1, 6)),
                           ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4).build([t])
    df = read(buf.getvalue()).tables[0].df
    assert {y for y in df["Year"] if str(y).strip()} == {"2000", "2001"}
    assert len(df) == 6


def test_merged_last_column_does_not_stretch_a_row():
    """Review: rows took their height from the last column, so a merged Source column made the
    first row of each block as tall as the block and the year landed on two rows."""
    from reportlab.platypus import Table as T
    rows = [["Year", "District", "Cases", "Source"],
            ["2000", "Patna", "1", "HMIS"], ["", "Gaya", "2", ""], ["", "Nalanda", "3", ""],
            ["2001", "Patna", "4", "NFHS"], ["", "Gaya", "5", ""], ["", "Nalanda", "6", ""]]
    t = T(rows)
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), .5, colors.black),
                           ("LINEBELOW", (0, 0), (-1, 0), .5, colors.black),
                           ("LINEAFTER", (0, 0), (-1, -1), .5, colors.black),
                           ("GRID", (1, 0), (2, -1), .5, colors.black),
                           ("LINEBELOW", (0, 3), (-1, 3), .5, colors.black),
                           ("SPAN", (0, 1), (0, 3)), ("SPAN", (0, 4), (0, 6)),
                           ("SPAN", (3, 1), (3, 3)), ("SPAN", (3, 4), (3, 6)),
                           ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4).build([t])
    df = read(buf.getvalue()).tables[0].df
    years = [str(y).strip() for y in df["Year"]]
    assert years.count("2000") == 1 and years.count("2001") == 1
    assert [str(s).strip() for s in df["Source"]].count("HMIS") == 1


# ---- 2026-12-16 (branch review) ----

def titled_pdf(pages: list[tuple[str, list[list]]]) -> bytes:
    """Each page with its own title line above its table."""
    buf = io.BytesIO()
    style = getSampleStyleSheet()["Normal"]
    story = []
    for n, (title, rows) in enumerate(pages, 1):
        story += [Paragraph(title, style), _grid(rows)]
        if n < len(pages):
            story.append(PageBreak())
    SimpleDocTemplate(buf, pagesize=A4).build(story)
    return buf.getvalue()


def test_pages_with_their_own_titles_stay_apart():
    rows = lambda state: [HEAD, *[[state, f"D{j}", str(j)] for j in range(3)]]  # noqa: E731
    out = read(titled_pdf([("Bihar - district cases 2019", rows("Bihar")),
                           ("Jharkhand - district cases 2019", rows("Jharkhand"))]))
    assert [len(t.df) for t in out.tables] == [3, 3]
    assert [t.locator.get("page") for t in out.tables] == [1, 2]


def test_a_title_repeated_on_every_page_still_joins():
    rows = [HEAD, *[["Bihar", f"D{j}", str(j)] for j in range(3)]]
    out = read(titled_pdf([("District wise Malaria Data", rows), ("District wise Malaria Data", rows)]))
    assert len(out.tables) == 1 and len(out.tables[0].df) == 6


def test_a_grown_file_whose_title_moved_on_is_the_same_table():
    saved = {"source": "file", "file_url": "u", "joined": True, "headings": ["a", "b"],
             "title": "Malaria data 2000 to 2024 (till April)", "pages": [1, 3]}
    grown = {**saved, "title": "Malaria data 2000 to 2024 (till June)", "pages": [2, 5]}
    assert feeds.locator_matches(saved, grown)
    other = {**saved, "title": "Dengue data 2000 to 2024 (till June)"}
    assert not feeds.locator_matches(saved, other)
    assert not feeds.locator_matches(saved, {**grown, "headings": ["a", "c"]})
