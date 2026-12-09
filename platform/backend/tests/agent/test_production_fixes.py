"""Fixes from the 2026-12-08 production review of Nima: one survey read per reply, a time
limit on source samples, run search, interrupted changes, usage limits, search lists
filled at startup, and the place check inside a chat turn."""
import time
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.helpers import turn_cache
from app.llm import client as llm_client
from app.llm.client import FakeLlm, LlmReply, ToolCall
from app.main import app
from app.models import AgentAction, AgentDocument, AgentMessage, LlmCall, WorkflowRun
from app.modules.agent import actions, conversations, limits
from app.modules.agent.capabilities.etl import sample
from app.modules.agent.capability import ToolError
from app.modules.agent.scope import AgentScope
from app.modules.workflows.etl.config import FetchSource
from tests.agent.test_etl_capability import _merged, make_workflow, scope, tool

client = TestClient(app)


# ---------- 6. the survey's data is read once per reply ----------

def test_dashboard_read_once_per_reply_and_each_caller_gets_a_copy(db, monkeypatch):
    from app.modules.merging import survey
    reads = []
    monkeypatch.setattr(survey, "_read_dashboard",
                        lambda db_, sid: reads.append(sid) or pd.DataFrame({"a": [1, 2]}))
    with turn_cache.active():
        first = survey.load_dashboard(db, 5)
        first["a"] = 99  # a caller changing its copy never reaches the next caller
        second = survey.load_dashboard(db, 5)
        survey.load_dashboard(db, 6)
    assert reads == [5, 6] and second["a"].tolist() == [1, 2]
    survey.load_dashboard(db, 5)  # outside a reply nothing is remembered
    assert reads == [5, 6, 5]


def test_aggregate_with_a_rate_reads_the_survey_once(db, monkeypatch):
    from app.modules.merging import survey
    reads = []
    monkeypatch.setattr(survey, "_read_dashboard", lambda db_, sid: reads.append(sid) or _merged())
    with turn_cache.active():
        for _ in range(3):
            tool("aggregate").handler(db, scope(2101), {"column": "inst_del_hmis",
                                                        "group_by": "state"})
    assert reads == [2101]


# ---------- 7. a source sample can't run past the reply's time ----------

def test_seconds_left_follows_the_reply_deadline():
    plain = AgentScope(partner_id=3, user_id="u", survey_id=1)
    assert sample.seconds_left(plain) == sample.SAMPLE_SECONDS
    soon = AgentScope(partner_id=3, user_id="u", survey_id=1,
                      extras={"deadline": time.monotonic() + 20})
    assert 7 < sample.seconds_left(soon) <= 8  # 20 s left minus 12 s for the answer


def test_slow_sample_gives_up_in_time_and_proposes_nothing(db, monkeypatch):
    make_workflow(db, 2601)
    monkeypatch.setattr(sample, "sample_fetch", lambda db_, sid, src: time.sleep(3) or {})
    monkeypatch.setattr(sample, "MIN_SAMPLE_SECONDS", 0)
    monkeypatch.setattr(sample, "SAMPLE_SECONDS", 0.3)
    started = time.monotonic()
    with pytest.raises(ToolError, match="took longer than"):
        tool("propose_add_source").handler(db, scope(2601), {"request": {
            "type": "csv", "url": "https://data.example.org/x.csv"}})
    assert time.monotonic() - started < 2
    assert db.query(AgentAction).filter(AgentAction.survey_id == 2601).count() == 0


def test_no_time_left_for_a_sample():
    with pytest.raises(sample.SampleTooSlow, match="not enough time"):
        sample.sample_within(1, FetchSource(key="x", label="x", refresh="every_run", request={
            "survey_id": 1, "type": "csv", "url": "https://data.example.org/x.csv"}), 2)


def test_chat_turn_puts_its_deadline_in_the_tool_scope(db):
    from app.modules.agent import registry
    from app.modules.agent.capability import Capability, Tool
    from app.modules.agent.loop import handle_message
    seen = []
    saved = dict(registry._CAPS)
    registry._CAPS.clear()
    registry.register(Capability(name="demo", description="d", tools=(
        Tool("peek", "x", {"type": "object", "properties": {}},
             lambda db_, s, a: seen.append(s.extras.get("deadline")) or {"ok": True}),)))
    try:
        fake = FakeLlm([LlmReply(tool_calls=[ToolCall("c1", "peek", {}, "{}")]),
                        LlmReply(content="Done.")])
        handle_message(db, AgentScope(partner_id=3, user_id="u", survey_id=1), "go", client=fake)
    finally:
        registry._CAPS.clear()
        registry._CAPS.update(saved)
    assert seen and seen[0] > time.monotonic()


# ---------- 10. a change cut off by a restart ----------

def test_interrupted_changes_are_marked_failed(db):
    s = AgentScope(partner_id=3, user_id="u", survey_id=2602)
    stuck = actions.create_pending(db, s, capability="etl", action_type="run_now", payload={},
                                   summary="x")
    waiting = actions.create_pending(db, s, capability="etl", action_type="run_now", payload={},
                                     summary="y")
    stuck.status = "applying"
    db.commit()
    assert actions.reap_interrupted(db) >= 1
    db.refresh(stuck); db.refresh(waiting)
    assert (stuck.status, stuck.error) == ("failed", actions.INTERRUPTED)
    assert waiting.status == "pending"


# ---------- 11. searching past refresh runs ----------

def _run(db, wf, day, status="succeeded", summary=None):
    from app.modules.agent.capabilities.etl.indexing import index_run
    when = datetime(*day, 3, tzinfo=timezone.utc)
    run = WorkflowRun(workflow_id=wf.id, workflow_version=1, trigger="scheduled", status=status,
                      summary=summary, error=None if summary else "HMIS fetch failed for Bihar",
                      created_at=when, finished_at=when)
    db.add(run); db.commit()
    index_run(db, run)
    return run


def test_search_runs_by_words_and_dates(db, monkeypatch):
    from app.modules.merging import survey
    monkeypatch.setattr(survey, "load_dashboard", lambda db_, sid=None: _merged())
    wf = make_workflow(db, 2603)
    march = _run(db, wf, (2026, 3, 2), "partial")
    _run(db, wf, (2026, 4, 2), summary={"first_run": True})
    search = tool("search_runs").handler
    found = search(db, scope(2603), {"text": "March refresh Bihar"})
    assert found["runs"][0]["id"] == march.id and "March 2026" in found["runs"][0]["text"]
    in_march = search(db, scope(2603), {"from_date": "2026-03-01", "to_date": "2026-03-31"})
    assert [r["id"] for r in in_march["runs"]] == [march.id]
    with pytest.raises(ToolError, match="date like"):
        search(db, scope(2603), {"from_date": "March"})


def test_search_runs_never_shows_another_partners_runs(db, monkeypatch):
    from app.modules.merging import survey
    monkeypatch.setattr(survey, "load_dashboard", lambda db_, sid=None: _merged())
    _run(db, make_workflow(db, 2604), (2026, 3, 2), "partial")
    make_workflow(db, 2604, partner=4)
    other = tool("search_runs").handler(db, scope(2604, partner=4), {"text": "Bihar"})
    assert other["runs"] == []


# ---------- 13. daily usage limits ----------

def _ask(survey_id, user):
    return client.post("/agent/chat", params={"user_id": user},
                       json={"survey_id": survey_id, "message": "hello"})


def test_daily_question_limit_per_person(db, monkeypatch):
    monkeypatch.setattr(settings, "llm_user_daily_messages", 2)
    monkeypatch.setattr(settings, "llm_daily_tokens", 0)
    s = AgentScope(partner_id=None, user_id="capped", survey_id=2605)
    convo = conversations.get_or_create(db, s)
    yesterday = limits.day_start() - timedelta(hours=1)
    db.add(AgentMessage(conversation_id=convo.id, role="user", content="old", created_at=yesterday))
    db.commit()
    for _ in range(2):
        conversations.append(db, convo, "user", "q")
    response = _ask(2605, "capped")
    assert response.status_code == 429
    assert "2 questions today" in response.json()["detail"]
    llm_client.set_client(FakeLlm([LlmReply(content="Hi.")]))
    try:
        assert _ask(2605, "someone-else").status_code == 200
    finally:
        llm_client.set_client(None)


def test_daily_token_budget_for_everyone(db, monkeypatch):
    monkeypatch.setattr(settings, "llm_user_daily_messages", 0)
    monkeypatch.setattr(settings, "llm_daily_tokens", 1000)
    since = limits.day_start()
    before = limits.tokens_today(db, since)
    db.add(LlmCall(purpose="chat", model="m", input_tokens=max(0, 1000 - before), output_tokens=1))
    db.commit()
    response = _ask(2606, "anyone")
    assert response.status_code == 429 and "usage limit" in response.json()["detail"]


def test_day_starts_at_midnight_ist():
    start = limits.day_start(datetime(2026, 12, 8, 20, 0, tzinfo=timezone.utc))  # 01:30 IST on the 9th
    assert start == datetime(2026, 12, 8, 18, 30, tzinfo=timezone.utc)


def test_chat_summary_runs_after_the_reply(db, monkeypatch):
    later = []
    monkeypatch.setattr(conversations, "summarise_later", lambda cid: later.append(cid))
    monkeypatch.setattr(settings, "llm_user_daily_messages", 0)
    monkeypatch.setattr(settings, "llm_daily_tokens", 0)
    llm_client.set_client(FakeLlm([LlmReply(content="Hi.")]))
    try:
        reply = _ask(2607, "u1").json()
    finally:
        llm_client.set_client(None)
    assert later == [reply["conversation_id"]]


# ---------- search lists filled at startup ----------

def test_catalogue_filled_when_missing_and_only_again_when_changed(db, monkeypatch):
    from app.modules.agent.rag import indexer
    from app.modules.agent.rag.store import Doc
    docs = [Doc("indicators", "x1", "Institutional deliveries"), Doc("sources", "s1", "HMIS")]
    monkeypatch.setattr(indexer, "catalogue_docs", lambda: list(docs))
    assert indexer.index_catalogue(db) == 2  # start from a known state
    assert indexer.ensure_catalogue(db) == 0  # unchanged: nothing written
    docs[:] = [Doc("indicators", "x2", "Immunisation")]
    assert indexer.ensure_catalogue(db) == 1
    shared = {k for (k,) in db.query(AgentDocument.doc_key)
              .filter(AgentDocument.collection.in_(indexer.SHARED),
                      AgentDocument.partner_id.is_(None), AgentDocument.survey_id.is_(None))}
    assert shared == {"x2"}  # rows that left the files are gone


def test_index_endpoint_is_hidden_from_the_api_docs():
    assert "/agent/index" not in client.get("/openapi.json").json()["paths"]


# ---------- 12. the place check inside a chat turn ----------

def test_number_beside_the_wrong_place_is_rewritten(db):
    from app.modules.agent import registry
    from app.modules.agent.capability import Capability, Tool
    from app.modules.agent.loop import handle_message
    states = {"summary": "rate by state", "groups": [{"name": "Bihar", "value": 45.2},
                                                     {"name": "Uttar Pradesh", "value": 38.7}]}
    saved = dict(registry._CAPS)
    registry._CAPS.clear()
    registry.register(Capability(name="demo", description="d", tools=(
        Tool("by_state", "x", {"type": "object", "properties": {}}, lambda d, s, a: states),)))
    try:
        fake = FakeLlm([LlmReply(tool_calls=[ToolCall("c1", "by_state", {}, "{}")]),
                        LlmReply(content="Bihar is at 38.7%."),
                        LlmReply(content="Bihar is at 45.2%.")])
        reply = handle_message(db, AgentScope(partner_id=3, user_id="u", survey_id=1), "Bihar?",
                               client=fake)
        assert reply.text == "Bihar is at 45.2%."
        assert "the figure for Uttar Pradesh, not Bihar" in fake.calls[-1][-1]["content"]

        stubborn = FakeLlm([LlmReply(tool_calls=[ToolCall("c1", "by_state", {}, "{}")]),
                            LlmReply(content="Bihar is at 38.7%."),
                            LlmReply(content="Bihar: 38.7%.")])
        text = handle_message(db, AgentScope(partner_id=3, user_id="u", survey_id=1), "Bihar?",
                              client=stubborn).text
        assert text.startswith("Here are the numbers I found:")
    finally:
        registry._CAPS.clear()
        registry._CAPS.update(saved)


# ---------- rankings are done by the code (2026-12-08: wrong top 10 from 50 unsorted rows) ----------

def _many_districts(n=120):
    """n districts in one HMIS period, values rising with the id; the biggest come last."""
    return pd.DataFrame([{"unique_id": i, "district_name_hmis": f"D{i}",
                          "state_name_hmis": "Bihar" if i <= 60 else "Gujarat",
                          "report_year_hmis": "2019-2020", "period_hmis": "MonthUpToMarch",
                          "inst_del_hmis": float(i * 10), "survey_id": 2701, "_dataset_id": "d"}
                         for i in range(1, n + 1)])


def test_top_n_is_ranked_over_every_place_not_the_first_50(db, monkeypatch):
    from app.modules.merging import survey
    monkeypatch.setattr(survey, "load_dashboard", lambda db_, sid=None: _many_districts())
    top = tool("aggregate").handler(db, scope(2701), {"column": "inst_del_hmis",
                                                      "group_by": "district", "limit": 3})
    assert [(g["rank"], g["name"], g["value"]) for g in top["groups"]] == [
        (1, "D120", 1200.0), (2, "D119", 1190.0), (3, "D118", 1180.0)]
    assert top["groups_total"] == 120 and "3 highest of 120" in top["shown"]
    low = tool("aggregate").handler(db, scope(2701), {"column": "inst_del_hmis",
                                                      "group_by": "district", "order": "lowest",
                                                      "limit": 2})
    assert [g["name"] for g in low["groups"]] == ["D1", "D2"]
    default = tool("aggregate").handler(db, scope(2701), {"column": "inst_del_hmis",
                                                          "group_by": "district"})
    assert len(default["groups"]) == 50 and default["groups"][0]["name"] == "D120"
    with pytest.raises(ToolError, match="highest or lowest"):
        tool("aggregate").handler(db, scope(2701), {"column": "inst_del_hmis",
                                                    "group_by": "district", "order": "best"})


def test_values_the_dashboard_does_not_rank_come_last_without_a_rank():
    from types import SimpleNamespace
    from app.modules.agent.capabilities.etl.tools import _ranked
    pct = SimpleNamespace(unit="%", kind="rate")
    rows = [{"name": "A", "value": 40.0}, {"name": "B", "value": 140.0},
            {"name": "C", "value": None}, {"name": "D", "value": 90.0}]
    out = _ranked(rows, {}, pct)
    assert [(g["name"], g["rank"]) for g in out["groups"]] == [("D", 1), ("A", 2), ("B", None), ("C", None)]
    assert out["groups"][2]["not_ranked"] == "over 100%"
    assert "2 highest of 2 ranked places (2 without a usable value" in out["shown"]


# ---------- ready-made figures (2026-12-08: literacy "rate" = literate ÷ illiterate) ----------

def _census_frame(survey_id=2801):
    """Two states; each district has a HMIS row and a Website-year row (Census repeated)."""
    rows = []
    for uid, district, state, total, young, literate in (
            (1, "Patna", "Bihar", 1000, 200, 480), (2, "Gaya", "Bihar", 800, 150, 400),
            (3, "Jaipur", "Rajasthan", 900, 100, 640)):
        for year, period in (("2019-2020", "MonthUpToMarch"), ("2026-2027", None)):
            rows.append({"unique_id": uid, "district_name_census": district, "state_name_census": state,
                         "total_population_both_sexes_census": total, "persons_aged_0_to_6_census": young,
                         "literate_population_both_sexes_census": literate,
                         "illiterate_population_both_sexes_census": total - literate,
                         "report_year_hmis": year if period else None, "period_hmis": period,
                         "year": year, "inst_del_hmis": 10.0 if period else None,
                         "survey_id": survey_id, "_dataset_id": "d"})
    return pd.DataFrame(rows)


@pytest.fixture
def census_survey(monkeypatch):
    from app.modules.merging import survey
    monkeypatch.setattr(survey, "load_dashboard", lambda db_, sid=None: _census_frame())
    return scope(2801)


def test_literacy_rate_is_the_dashboards_figure_over_people_aged_7_and_above(db, census_survey):
    with turn_cache.active():
        out = tool("aggregate").handler(db, census_survey, {"column": "KPI-03", "group_by": "state",
                                                            "order": "lowest"})
    # Bihar: (480 + 400) / (800 + 650) = 60.69 %; Rajasthan: 640 / 800 = 80 %. Census once per district.
    assert [(g["name"], round(g["value"], 2)) for g in out["groups"]] == [("Bihar", 60.69),
                                                                          ("Rajasthan", 80.0)]
    assert out["name"] == "Literacy Rate" and out["period"] == "Census 2011"
    assert "aged 7 and above" in out["based_on"] and "__rpt" not in out["summary"]
    assert out["summary"].startswith("Literacy Rate by state")


def test_building_a_rate_the_dashboard_already_has_is_refused(db, census_survey):
    with turn_cache.active(), pytest.raises(ToolError, match="column 'KPI-03'"):
        tool("aggregate").handler(db, census_survey, {
            "column": "literate_population_both_sexes_census", "group_by": "state",
            "denominator": "illiterate_population_both_sexes_census", "scale": 100})


def test_a_home_made_rate_says_so_and_over_100_is_not_a_percentage(db, census_survey):
    with turn_cache.active():
        out = tool("aggregate").handler(db, census_survey, {
            "column": "total_population_both_sexes_census",
            "denominator": "persons_aged_0_to_6_census", "scale": 100})
    assert "built by the assistant" in out["based_on"]
    assert "not a percentage" in out["warning"]


def test_list_columns_shows_ready_made_figures_first_with_their_formula(db, census_survey):
    from app.modules.agent.capabilities.etl.indexing import index_columns
    index_columns(db, 3, 2801)  # a refresh run or a merge does this for a real survey
    with turn_cache.active():
        out = tool("list_columns").handler(db, census_survey, {"text": "literacy"})
    first = out["columns"][0]
    assert (first["column"], first["ready_made"]) == ("KPI-03", True)
    assert "aged 7 and above" in first["formula"] and "use_first" in out


def test_census_figures_are_labelled_census_2011_not_the_hmis_period(db, census_survey):
    with turn_cache.active():
        pop = tool("aggregate").handler(db, census_survey, {"column": "total_population_both_sexes_census"})
        hmis = tool("aggregate").handler(db, census_survey, {"column": "inst_del_hmis"})
    assert pop["period"] == "Census 2011" and pop["summary"].endswith("Census 2011")
    assert pop["overall"]["total_population_both_sexes_census"]["value"] == 2700
    assert hmis["period"] == "2019-2020 MonthUpToMarch"
