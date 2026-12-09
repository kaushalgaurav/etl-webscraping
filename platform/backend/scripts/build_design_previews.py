"""Make the report picker's preview pictures: each design's cover and first inside page.

    venv/bin/python scripts/build_design_previews.py

Prints one sample report per design through the real pipeline (dashboard view →
render.html → the report browser), then saves PDF pages 1 and 2 as
`templates/designs/<key>/preview-cover.png` and `preview-page.png`. The sample is the
dashboard tests' hand-made Bihar survey (tests/dashboard/helpers.py), so no database is
read. Re-run whenever a design or the report layout changes, and commit the pictures;
servers upload them to S3 on the first `/dashboard-report/designs` call
(dashboard_report/previews.py).
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

WIDTH = 600  # px; the picker shows them small, a click shows them a little larger
SURVEY_NAME = "Sample survey"
STATE = "Bihar"


def sample_view(db) -> dict:
    from app.modules.dashboard import service
    from app.modules.dashboard.scope import Filters
    from tests.dashboard import helpers

    # The test frame's counts are tiny (Bihar = 450 people); scaled to Bihar's real order of
    # size so the cards read like a real report. Rates are unchanged by the scaling. The
    # test's deliberate >100% value and its unlabelled ANC figure are left out.
    df = helpers.merged_frame()
    census = [c for c in df.columns if c.endswith("_census")]
    df[census] = df[census] * 230_000
    df["deliveries_hmis"] = df["deliveries_hmis"] * 3_000
    df["pct_inst_del_hmis"] = df["pct_inst_del_hmis"].clip(upper=95.0)
    df = df.drop(columns=["pct_anc4_hmis"])
    ctx = helpers.context(df)
    service.get_context = lambda _db, _sid: ctx
    return service.view(db, 1, Filters(state=STATE), list(service.SECTIONS) + ["insights"])


def to_png(pdf: bytes, index: int) -> bytes:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf)
    page = doc[index]
    image = page.render(scale=WIDTH / page.get_width()).to_pil().convert("RGB")
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


def main() -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.modules.dashboard_report import designs, printer, render

    import app.models  # noqa: F401  (registers every table)
    from app.db.base import Base

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)   # an empty, in-memory database: nothing real is read
    with Session(engine) as db:
        view = sample_view(db)
    maps = render.maps_for(view)
    with printer.Printer() as chrome:
        for key in designs.DESIGNS:
            pdf = chrome.pdf(render.html(view, design=key, survey_name=SURVEY_NAME, maps=maps))
            folder = designs.TEMPLATES_DIR / "designs" / key
            for index, which in enumerate(designs.PREVIEWS):
                data = to_png(pdf, index)
                (folder / f"preview-{which}.png").write_bytes(data)
                print(f"{key}/preview-{which}.png  {len(data) // 1024} KB")


if __name__ == "__main__":
    main()
