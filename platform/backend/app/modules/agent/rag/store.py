"""Where the assistant's searchable text lives, and how it is searched.

Two backends over one table, `agent_documents`:
- KeywordStore: token overlap + difflib similarity, the same idea as
  `merging/semantic.py`. Works everywhere, no extra install.
- PgVectorStore: cosine distance on an `embedding vector(384)` column, on
  Postgres with the `vector` extension and sentence-transformers installed.

Rows with no partner / survey are shared; a search sees shared rows plus the
rows of its own partner and survey, never another's.
"""
import logging
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Protocol

from sqlalchemy import inspect, or_, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import AgentDocument, utcnow
from app.modules.agent.rag import embed as embedding

log = logging.getLogger(__name__)


@dataclass
class Doc:
    collection: str
    doc_key: str
    text: str
    metadata: dict = field(default_factory=dict)
    partner_id: int | None = None
    survey_id: int | None = None


@dataclass
class Hit:
    doc: Doc
    score: float


class VectorStore(Protocol):
    def upsert(self, db: Session, docs: list[Doc]) -> int: ...
    def delete(self, db: Session, collection: str, *, partner_id=None, survey_id=None) -> int: ...
    def search(self, db: Session, collection: str, query: str, *, partner_id: int | None,
               survey_id: int | None, k: int = 8) -> list[Hit]: ...
    def keys(self, db: Session, collection: str, *, partner_id: int | None,
             survey_id: int | None) -> set[str]: ...


def _same(column, value):
    return column.is_(None) if value is None else column == value


def _visible(column, value):
    return column.is_(None) if value is None else or_(column.is_(None), column == value)


def _doc(row: AgentDocument) -> Doc:
    return Doc(row.collection, row.doc_key, row.text, row.meta or {}, row.partner_id, row.survey_id)


_TOKEN = re.compile(r"[a-z0-9]+")


def _tokens(value: str) -> set[str]:
    return set(_TOKEN.findall((value or "").lower()))


class KeywordStore:
    def _upsert_rows(self, db: Session, docs: list[Doc]) -> list[AgentDocument]:
        rows = []
        for doc in docs:
            row = (db.query(AgentDocument)
                   .filter(AgentDocument.collection == doc.collection,
                           AgentDocument.doc_key == doc.doc_key,
                           _same(AgentDocument.partner_id, doc.partner_id),
                           _same(AgentDocument.survey_id, doc.survey_id)).first())
            if row is None:
                row = AgentDocument(collection=doc.collection, doc_key=doc.doc_key,
                                    partner_id=doc.partner_id, survey_id=doc.survey_id)
                db.add(row)
            row.text, row.meta, row.updated_at = doc.text, doc.metadata, utcnow()
            rows.append(row)
        db.flush()
        return rows

    def upsert(self, db: Session, docs: list[Doc]) -> int:
        self._upsert_rows(db, docs)
        db.commit()
        return len(docs)

    def delete(self, db: Session, collection: str, *, partner_id=None, survey_id=None) -> int:
        removed = (db.query(AgentDocument)
                   .filter(AgentDocument.collection == collection,
                           _same(AgentDocument.partner_id, partner_id),
                           _same(AgentDocument.survey_id, survey_id))
                   .delete(synchronize_session=False))
        db.commit()
        return removed

    def keys(self, db: Session, collection: str, *, partner_id: int | None,
             survey_id: int | None) -> set[str]:
        """Every doc key in exactly this partner/survey scope (a plain query, no ranking)."""
        return {k for (k,) in db.query(AgentDocument.doc_key)
                .filter(AgentDocument.collection == collection,
                        _same(AgentDocument.partner_id, partner_id),
                        _same(AgentDocument.survey_id, survey_id))}

    def _candidates(self, db, collection, partner_id, survey_id):
        return (db.query(AgentDocument)
                .filter(AgentDocument.collection == collection,
                        _visible(AgentDocument.partner_id, partner_id),
                        _visible(AgentDocument.survey_id, survey_id)))

    def search(self, db: Session, collection: str, query: str, *, partner_id: int | None,
               survey_id: int | None, k: int = 8) -> list[Hit]:
        wanted = _tokens(query)
        lowered = (query or "").lower()
        hits = []
        for row in self._candidates(db, collection, partner_id, survey_id):
            have = _tokens(row.text)
            overlap = len(wanted & have) / len(wanted) if wanted else 0.0
            ratio = SequenceMatcher(None, lowered, row.text.lower()).ratio()
            hits.append(Hit(_doc(row), round(0.7 * overlap + 0.3 * ratio, 4)))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:k]


class PgVectorStore(KeywordStore):
    """Keyword table plus embeddings; search by cosine distance."""

    def upsert(self, db: Session, docs: list[Doc]) -> int:
        rows = self._upsert_rows(db, docs)
        vectors = embedding.embed([d.text for d in docs], is_query=False) if docs else []
        for row, vector in zip(rows, vectors):
            db.execute(text("UPDATE agent_documents SET embedding = CAST(:v AS vector) "
                            "WHERE id = :id"), {"v": str(vector), "id": row.id})
        db.commit()
        return len(docs)

    def search(self, db: Session, collection: str, query: str, *, partner_id: int | None,
               survey_id: int | None, k: int = 8) -> list[Hit]:
        # An exact scan on purpose (the migration builds no approximate index):
        # an HNSW scan returns ~40 rows before the collection/scope filter, so a
        # survey's rows could be missed entirely. These tables hold thousands of
        # rows, which an exact scan handles easily.
        vector = str(embedding.embed([query], is_query=True)[0])
        scope = ("(partner_id IS NULL OR partner_id = :p)" if partner_id is not None
                 else "partner_id IS NULL")
        scope += (" AND (survey_id IS NULL OR survey_id = :s)" if survey_id is not None
                  else " AND survey_id IS NULL")
        rows = db.execute(text(
            "SELECT id, 1 - (embedding <=> CAST(:v AS vector)) AS score FROM agent_documents "
            f"WHERE collection = :c AND embedding IS NOT NULL AND {scope} "
            "ORDER BY embedding <=> CAST(:v AS vector) LIMIT :k"),
            {"v": vector, "c": collection, "p": partner_id, "s": survey_id, "k": k}).all()
        by_id = {r.id: r for r in db.query(AgentDocument)
                 .filter(AgentDocument.id.in_([r.id for r in rows]))}
        return [Hit(_doc(by_id[r.id]), float(r.score)) for r in rows if r.id in by_id]


_choice: str | None = None


def _pgvector_ready(db: Session) -> bool:
    conn = db.connection()
    if conn.dialect.name != "postgresql" or not embedding.available():
        return False
    has_ext = conn.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).first()
    columns = {c["name"] for c in inspect(conn).get_columns("agent_documents")}
    return bool(has_ext) and "embedding" in columns


def get_store(db: Session) -> VectorStore:
    global _choice
    if _choice is None:
        wanted = settings.rag_backend
        _choice = "pgvector" if wanted != "keyword" and _pgvector_ready(db) else "keyword"
        if wanted == "pgvector" and _choice != "pgvector":
            log.warning("rag_backend=pgvector but pgvector/sentence-transformers is not ready; "
                        "using keyword search")
        log.info("assistant search backend: %s", _choice)
    return PgVectorStore() if _choice == "pgvector" else KeywordStore()
