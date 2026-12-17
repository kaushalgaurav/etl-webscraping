"""test doc.pdf's layout from upload to Dashboard: a table over four pages, State and Year printed
once in the middle of their blocks, one heading written "Sta te", a state name split over two rows,
years 2023 and 2024 with 2024 a part year, and a district name shared by two states."""
import io

from fastapi.testclient import TestClient
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Table, TableStyle

from app.main import app
from app.models import UploadMaster
from app.modules.dashboard import context as dashboard_context
from app.modules.merging import run, survey
from app.modules.scraping import understand
from app.modules.upload_warehouse import service as upload_service
from app.modules.uploads import reading, saving, service, storage
from tests.web_warehouse.helpers import new_survey
from tests.web_warehouse.test_merge import census

client = TestClient(app)
TITLE = "District wise Malalria Data 2000 to 2024 (till April)"
HEAD = ["State", "District", "Year", "Total Cases", "Total Deaths"]


def malaria_pdf() -> bytes:
    def block(state, year, rows):
        out = []
        for i, (district, cases, deaths) in enumerate(rows):
            label = state if (i == 1 and isinstance(state, str)) else (
                "" if isinstance(state, str) else state[min(i, 1)])
            out.append([label, district, year if i == 1 and state == "Bihar" else "",
                        str(cases), str(deaths)])
        return out

    pages = []
    for year in ("2023", "2024"):
        base = 10 if year == "2023" else 20
        pages.append(block("Bihar", year, [("Patna", base, 1), ("Gaya", base + 1, 2), ("Nalanda", base + 2, 0)]))
        # "Andaman And Nicobar" / "Islands" printed on two rows of the block
        an = block(("Andaman And Nicobar", "Islands"), year, [("Nicobars", base, 0), ("South Andaman", base + 5, 1)])
        pages.append(an)
    style = getSampleStyleSheet()["Normal"]
    story = []
    for n, rows in enumerate(pages):
        if n == 0:
            story.append(Paragraph(TITLE, style))
        heads = ["Sta te" if n == 1 else "State", *HEAD[1:]]
        table = Table([heads, *rows])
        table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
        story.append(table)
        if n < len(pages) - 1:
            story.append(PageBreak())
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4).build(story)
    return buf.getvalue()


def test_malaria_pdf_to_dashboard(db):
    content = malaria_pdf()
    batch, files = service.create_batch(db, [{"name": "malaria.pdf", "size": len(content)}])
    storage.save_local(files[0], io.BytesIO(content), 10_000_000)
    service.start(db, batch.key)
    reading.run_read(db, batch.key, lambda _m: None)
    tables = service.manifest(db, batch.key)["tables"]
    assert len(tables) == 1                                   # four pages, one table
    proposal = tables[0]["signals"]["proposal"]
    assert proposal["needs"] == [] and proposal["years"][-1] == "2024 (till April)"

    s = new_survey()
    census(s)
    item = {"finding_id": tables[0]["finding_id"], "name": "Malaria",
            **understand.item_from(proposal)}
    saving.claim_for_import(db, batch.key, [item])
    saved = saving.run_import(db, batch.key, s, [item])["items"][0]
    key = saved["upload_table_id"]
    upload_service.build_clean(db, survey_id=s, table=key)
    upload_service.build_master(db, survey_id=s, table=key)

    master = db.query(UploadMaster).filter_by(survey_id=s).all()
    by_district = {}
    for m in master:
        by_district.setdefault(m.district_name, set()).add(m.year)
    assert len(by_district) == 5                              # every district kept
    assert all(years == {"2023", "2024 (till April)"} for years in by_district.values())

    run.run_merge(db, {"survey_id": s, "connectors": ["census"], "upload_tables": [key]})
    dashboard_context.invalidate(s)
    df = survey.load_dashboard(db, s)
    assert {"2023", "2024 (till April)"} <= set(df["year"].dropna())

    view = client.post(f"/dashboards/{s}/view", json={})
    assert view.status_code == 200, view.text
    for finding in view.json()["findings"]:
        assert not (finding["type"] == "change" and "2023" in finding["sentence"]
                    and "2024" in finding["sentence"])
