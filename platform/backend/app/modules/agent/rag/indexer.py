"""Fill the shared search collections from the reference data in `constants/`."""
import csv
import json
from pathlib import Path

from sqlalchemy.orm import Session

from app.constants import dashboard_kpis, kpi_catalog
from app.modules.agent.rag.store import Doc, get_store

CONSTANTS = Path(__file__).resolve().parents[3] / "constants"
SOURCES_JSON = Path(__file__).resolve().parents[2] / "sources" / "seed_sources.json"


def hmis_labels() -> dict[str, dict]:
    with (CONSTANTS / "hmis_indicators.tsv").open(encoding="utf-8", newline="") as fh:
        return {row["variable"]: row for row in csv.DictReader(fh, delimiter="\t")}


def catalogue_docs() -> list[Doc]:
    docs = [Doc("indicators", var, " | ".join(filter(None, (row["indicator"], row["programme"],
                                                          row["grouping"]))),
                {"kind": "hmis", "variable": var, "label": row["indicator"]})
            for var, row in hmis_labels().items()]
    docs += [Doc("indicators", k["id"], f"{k['name']}: {k['meaning']}",
                 {"kind": "dashboard_card", "id": k["id"], "unit": k["unit"]})
             for k in dashboard_kpis.KPIS]
    docs += [Doc("indicators", f"template:{e['id']}",
                 " | ".join(filter(None, (e.get("name"), e.get("theme")))),
                 {"kind": "template", "id": e["id"], "theme": e.get("theme")})
             for e in kpi_catalog.load_catalog()]
    for source in json.loads(SOURCES_JSON.read_text(encoding="utf-8")):
        docs.append(Doc("sources", source["name"], " | ".join(filter(None, (
            source["name"], source.get("publisher"), source.get("theme"), source.get("notes")))),
            {"connector": source.get("connector"), "source_page": source.get("source_page")}))
    return docs


def index_catalogue(db: Session) -> int:
    """(Re)index the shared collections; returns how many documents were written."""
    return get_store(db).upsert(db, catalogue_docs())
