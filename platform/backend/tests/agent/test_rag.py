"""RAG store (keyword backend), catalogue indexing, runner listeners (Plan 2, Task 8)."""
import pytest

from app.models import Workflow, WorkflowRun
from app.modules.agent.rag import indexer
from app.modules.agent.rag.store import Doc, KeywordStore, get_store
from app.modules.workflows import runner


def _hmis_docs(survey_id=None, partner_id=None):
    rows = [("inst_deliveries", "Number of Institutional Deliveries conducted"),
            ("anc_reg", "Total number of pregnant women Registered for ANC"),
            ("bcg", "Number of children immunized with BCG"),
            ("home_deliveries", "Number of Home Deliveries attended by SBA")]
    return [Doc("t_indicators", key, text, {"variable": key}, partner_id, survey_id)
            for key, text in rows]


def test_keyword_search_finds_institutional_deliveries(db):
    store = KeywordStore()
    assert store.upsert(db, _hmis_docs()) == 4
    hits = store.search(db, "t_indicators", "institutional deliveries", partner_id=None,
                        survey_id=None, k=3)
    assert hits[0].doc.doc_key == "inst_deliveries"
    assert hits[0].score > hits[1].score
    assert len(hits) == 3


def test_scope_filter_hides_other_survey_and_partner(db):
    store = KeywordStore()
    store.upsert(db, [Doc("t_scoped", "shared", "BCG coverage shared", {}, None, None),
                      Doc("t_scoped", "mine", "BCG coverage mine", {}, 3, 7),
                      Doc("t_scoped", "other_survey", "BCG coverage other", {}, 3, 8),
                      Doc("t_scoped", "other_partner", "BCG coverage partner", {}, 4, 7)])
    keys = {h.doc.doc_key for h in store.search(db, "t_scoped", "BCG coverage", partner_id=3,
                                                survey_id=7)}
    assert keys == {"shared", "mine"}


def test_upsert_replaces_same_key(db):
    store = KeywordStore()
    store.upsert(db, [Doc("t_upsert", "k", "old text", {}, 3, 7)])
    store.upsert(db, [Doc("t_upsert", "k", "new text", {"v": 2}, 3, 7)])
    hits = store.search(db, "t_upsert", "text", partner_id=3, survey_id=7)
    assert [(h.doc.text, h.doc.metadata) for h in hits] == [("new text", {"v": 2})]
    assert store.delete(db, "t_upsert", partner_id=3, survey_id=7) == 1
    assert store.search(db, "t_upsert", "text", partner_id=3, survey_id=7) == []


def test_sqlite_uses_keyword_store(db):
    assert isinstance(get_store(db), KeywordStore)


def test_index_catalogue(db):
    count = indexer.index_catalogue(db)
    assert count > 200
    store = KeywordStore()
    top = store.search(db, "indicators", "pregnant women registered for ANC", partner_id=None,
                       survey_id=None, k=1)
    assert top[0].doc.doc_key == "anc_reg"
    assert store.search(db, "sources", "census", partner_id=None, survey_id=None, k=1)
    assert indexer.index_catalogue(db) == count  # idempotent


def test_runner_listener_called_and_errors_swallowed(db, monkeypatch):
    from pydantic import BaseModel
    from app.modules.workflows import registry
    from app.modules.workflows.context import StepResult
    from app.modules.workflows.registry import Step, WorkflowType

    class Cfg(BaseModel):
        pass

    registry.register(WorkflowType("t_listen", Cfg, (Step("a", lambda c: StepResult("succeeded")),)))
    seen = []
    monkeypatch.setattr(runner, "_listeners", [])
    runner.add_listener(lambda db_, run: seen.append(run.status))
    runner.add_listener(lambda db_, run: (_ for _ in ()).throw(RuntimeError("listener broke")))
    wf = Workflow(type="t_listen", partner_id=None, survey_id=1801, name="l", config={},
                  schedule={"kind": "manual"})
    db.add(wf); db.commit()
    run = runner.start_run(db, wf.id, "manual", submit=False)
    runner.execute_run(run.id)
    db.expire_all()
    assert seen == ["succeeded"]
    assert db.get(WorkflowRun, run.id).status == "succeeded"


def test_keys_lists_a_surveys_documents_without_searching(db):
    store = KeywordStore()
    store.upsert(db, [Doc("t_keys", f"col_{i}", f"column {i}", {}, 3, 7) for i in range(60)]
                 + [Doc("t_keys", "other", "x", {}, 3, 8), Doc("t_keys", "shared", "x", {})])
    assert store.keys(db, "t_keys", partner_id=3, survey_id=7) == {f"col_{i}" for i in range(60)}


def test_survey_columns_do_not_use_similarity_search(db, monkeypatch):
    from app.modules.agent.capabilities.etl import tools
    from app.modules.agent.scope import AgentScope
    store = KeywordStore()
    store.upsert(db, [Doc("columns", f"c{i}_hmis", f"c {i}", {}, 3, 2501) for i in range(50)])
    monkeypatch.setattr(KeywordStore, "search", lambda *a, **k: pytest.fail("searched"))
    assert len(tools._survey_columns(db, AgentScope(3, "u", 2501))) == 50
