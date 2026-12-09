"""Fill the shared search collections from the reference data in `constants/`.

Done by itself at startup (`start_background_indexing`): the lists are filled
when missing and refilled only when the reference files changed (a fingerprint
of their text is kept in `agent_documents`, collection `_meta`, never searched).
"""
import csv
import hashlib
import json
import logging
import threading
from pathlib import Path

from sqlalchemy.orm import Session

from app.constants import dashboard_kpis, kpi_catalog
from app.core.config import settings
from app.db.session import SessionLocal
from app.models import AgentDocument
from app.modules.agent.rag.store import Doc, KeywordStore, get_store

log = logging.getLogger(__name__)
SHARED = ("indicators", "sources")
META = Doc("_meta", "catalogue", "")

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


def fingerprint(docs: list[Doc]) -> str:
    body = json.dumps([[d.collection, d.doc_key, d.text, d.metadata] for d in docs],
                      sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _stored_fingerprint(db: Session) -> str | None:
    row = (db.query(AgentDocument.text)
           .filter(AgentDocument.collection == META.collection, AgentDocument.doc_key == META.doc_key,
                   AgentDocument.partner_id.is_(None), AgentDocument.survey_id.is_(None)).first())
    return row[0] if row else None


def index_catalogue(db: Session) -> int:
    """(Re)index the shared collections from scratch; returns how many documents were written.
    Rows that left the reference files are removed too."""
    docs = catalogue_docs()
    store = get_store(db)
    for collection in SHARED:
        store.delete(db, collection, partner_id=None, survey_id=None)
    written = store.upsert(db, docs)
    KeywordStore().upsert(db, [Doc(META.collection, META.doc_key, fingerprint(docs))])
    return written


def ensure_catalogue(db: Session) -> int:
    """Index the shared collections only when missing or out of date; returns how many
    documents were written (0 = already up to date)."""
    if _stored_fingerprint(db) == fingerprint(catalogue_docs()):
        return 0
    return index_catalogue(db)


def _index_quietly() -> None:
    db = SessionLocal()
    try:
        written = ensure_catalogue(db)
        if written:
            log.info("assistant search lists filled: %s documents", written)
    except Exception:  # noqa: BLE001 — e.g. the agent tables' migration isn't applied yet
        db.rollback()
        log.warning("assistant search lists not filled at startup", exc_info=True)
    finally:
        db.close()


def start_background_indexing() -> threading.Thread | None:
    """At startup, in the background: loading the search model can take a while and
    must not hold up the server."""
    if not settings.agent_index_on_startup:
        return None
    thread = threading.Thread(target=_index_quietly, name="agent-index", daemon=True)
    thread.start()
    return thread
