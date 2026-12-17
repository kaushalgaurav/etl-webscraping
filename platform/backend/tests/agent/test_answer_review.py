"""Before a data answer is sent, one short check: does it answer every part of the question
and say the cautions its data carried? If not, Nima finishes it once (2026-12-08: "by what %"
went unanswered; a Measles→MR recording change was ranked as a real jump)."""
import json

import pytest

from app.core.config import settings
from app.llm.client import FakeLlm, LlmReply, ToolCall
from app.modules.agent import registry
from app.modules.agent.capabilities.etl import CAPABILITY, query_tools
from app.modules.agent.loop import handle_message
from app.modules.agent.query import breaks
from app.modules.agent.query.view import build_view
from app.modules.agent.scope import AgentScope
from tests.agent.query.helpers import context, merged

SCOPE = AgentScope(partner_id=3, user_id="u", survey_id=9501)
FULL = "Full year (Apr–Mar)"


@pytest.fixture
def view(monkeypatch):
    monkeypatch.setattr(breaks, "MIN_DISTRICTS", 1)
    df = merged()
    df["inst_del_prev_hmis"] = df["inst_del_hmis"] * 0.05  # a recording change
    v = build_view(context(df))
    monkeypatch.setattr(settings, "agent_data_tools", "query")
    monkeypatch.setattr(settings, "agent_review_answers", True)
    monkeypatch.setattr(query_tools, "get_view", lambda db_, sid: v)
    saved = dict(registry._CAPS)
    registry._CAPS.clear()
    registry.register(CAPABILITY)
    yield v
    registry._CAPS.clear()
    registry._CAPS.update(saved)


def _name(view, column):
    return next(f.name for f in view.figures if f.column == column)


def _query(call_id, sql):
    args = {"sql": sql, "explain": "home deliveries by year"}
    return LlmReply(tool_calls=[ToolCall(call_id, "run_query", args, json.dumps(args))])


def _by_year(view, column):
    return (f"SELECT year, SUM({_name(view, column)}) AS total FROM hmis WHERE period = '{FULL}' "
            "GROUP BY year ORDER BY year")


def _change(view, column):
    n = _name(view, column)
    return (f"SELECT ROUND((SUM(CASE WHEN year = '2019-2020' THEN {n} END) - SUM(CASE WHEN year = '2018-2019' "
            f"THEN {n} END)) * 100.0 / SUM(CASE WHEN year = '2018-2019' THEN {n} END), 2) AS change_pct "
            f"FROM hmis WHERE period = '{FULL}'")


def test_a_missing_part_is_finished_before_sending(db, view):
    llm = FakeLlm([_query("c1", _by_year(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries fell from 385 to 350."),
                   LlmReply(content='{"complete": false, "missing": "the % change"}'),
                   _query("c2", _change(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries fell from 385 to 350, down 9.09%.")])
    reply = handle_message(db, SCOPE, "Did home deliveries rise or fall, and by what %?", client=llm)
    assert "9.09" in reply.text and "385" in reply.text
    review = json.dumps(llm.calls[2])
    assert "by what %" in review and "fell from 385 to 350" in review
    assert "the % change" in llm.calls[3][-1]["content"]
    assert not llm.replies


def test_a_complete_answer_is_sent_as_it_is(db, view):
    llm = FakeLlm([_query("c1", _change(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries fell 9.09%."),
                   LlmReply(content='{"complete": true, "missing": ""}')])
    reply = handle_message(db, SCOPE, "By what % did home deliveries change?", client=llm)
    assert reply.text.startswith("Home deliveries fell 9.09%.")
    assert not llm.replies


def test_the_reviewer_sees_the_datas_cautions(db, view):
    llm = FakeLlm([_query("c1", _by_year(view, "inst_del_hmis")),
                   LlmReply(content="Institutional deliveries rose sharply."),
                   LlmReply(content='{"complete": false, "missing": "the recording change caution"}'),
                   LlmReply(content="Institutional deliveries rose, but the two years are not like for "
                                    "like: what is recorded changed.")])
    reply = handle_message(db, SCOPE, "How did institutional deliveries change?", client=llm)
    assert "not like for like" in json.dumps(llm.calls[2])
    assert "not like for like" in reply.text


def test_an_unreadable_review_keeps_the_answer(db, view):
    llm = FakeLlm([_query("c1", _change(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries fell 9.09%."),
                   LlmReply(content="sure, looks fine")])
    reply = handle_message(db, SCOPE, "By what % did home deliveries change?", client=llm)
    assert reply.text.startswith("Home deliveries fell 9.09%.")


def test_the_review_runs_once_per_turn(db, view):
    llm = FakeLlm([_query("c1", _by_year(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries fell from 385 to 350."),
                   LlmReply(content='{"complete": false, "missing": "the % change"}'),
                   LlmReply(content="Home deliveries fell from 385 to 350.")])
    reply = handle_message(db, SCOPE, "Did home deliveries fall, and by what %?", client=llm)
    assert "385" in reply.text and not llm.replies


def test_no_review_without_data(db, view):
    llm = FakeLlm([LlmReply(content="I'm Nima.")])
    reply = handle_message(db, SCOPE, "What's your name?", client=llm)
    assert reply.text == "I'm Nima."


def test_review_off_by_setting(db, view, monkeypatch):
    monkeypatch.setattr(settings, "agent_review_answers", False)
    llm = FakeLlm([_query("c1", _change(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries fell 9.09%.")])
    reply = handle_message(db, SCOPE, "By what % did home deliveries change?", client=llm)
    assert reply.text.startswith("Home deliveries fell 9.09%.")


def test_without_cautions_the_reviewer_is_not_asked_about_them(db, view):
    # a plain total (a % change of counts carries the "a %, not points" note since 2026-12-09)
    llm = FakeLlm([_query("c1", _by_year(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries fell from 385 to 350."),
                   LlmReply(content='{"complete": true, "missing": ""}')])
    handle_message(db, SCOPE, "By what % did home deliveries change?", client=llm)
    assert "caution" not in llm.calls[2][-1]["content"].lower()


def test_the_reviewer_sees_which_figures_were_used(db, view):
    home = next(f for f in view.figures if f.column == "home_del_hmis")
    llm = FakeLlm([_query("c1", _change(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries fell 9.09%."),
                   LlmReply(content='{"complete": true, "missing": ""}')])
    handle_message(db, SCOPE, "By what % did home deliveries change?", client=llm)
    prompt = llm.calls[2][-1]["content"]
    assert home.label in prompt and "internal" in prompt.lower()


def test_the_reviewer_asks_comparisons_to_go_beyond_two_overall_figures(db, view):
    llm = FakeLlm([_query("c1", _change(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries fell 9.09%."),
                   LlmReply(content='{"complete": true, "missing": ""}')])
    handle_message(db, SCOPE, "By what % did home deliveries change?", client=llm)
    assert "groups of places" in llm.calls[2][-1]["content"]


def test_out_of_steps_nima_is_told_not_to_blame_the_data(db, view, monkeypatch):
    from app.modules.agent import tooling
    monkeypatch.setattr(tooling, "MAX_TOOL_CALLS", 1)
    monkeypatch.setattr(settings, "agent_review_answers", False)
    llm = FakeLlm([_query("c1", _change(view, "home_del_hmis")), _query("c2", _change(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries fell 9.09%.")])
    handle_message(db, SCOPE, "By what % did home deliveries change?", client=llm)
    limit = llm.calls[2][-1]["content"]
    assert "couldn't finish" in limit and "lacks" in limit


def test_ten_steps_per_question():
    from app.modules.agent import tooling
    assert tooling.MAX_TOOL_CALLS == 10


def test_the_reviewer_sees_the_lookups_and_checks_missing_data_claims(db, view):
    llm = FakeLlm([LlmReply(tool_calls=[ToolCall("c1", "describe_data", {"text": "crude birth rate"},
                                                 json.dumps({"text": "crude birth rate"}))]),
                   LlmReply(content="The survey has no population figures."),
                   LlmReply(content='{"complete": true, "missing": ""}')])
    handle_message(db, SCOPE, "Crude birth rate by state?", client=llm)
    prompt = llm.calls[2][-1]["content"]
    assert "describe_data" in prompt and "crude birth rate" in prompt
    assert "doesn't have" in prompt


# ---- 2026-12-09 production eval: the check mistook Nima's own look-ups for the answer ----

def test_internal_names_are_found_by_code_even_when_the_model_misses_them(db, view):
    home = _name(view, "home_del_hmis")
    llm = FakeLlm([_query("c1", _change(view, "home_del_hmis")),
                   LlmReply(content=f"Home deliveries ({home}) fell 9.09%."),
                   LlmReply(content='{"complete": true, "missing": ""}'),
                   LlmReply(content="Home deliveries fell 9.09%.")])
    reply = handle_message(db, SCOPE, "By what % did home deliveries change?", client=llm)
    assert home in llm.calls[3][-1]["content"] and "plain words" in llm.calls[3][-1]["content"]
    assert reply.text.startswith("Home deliveries fell 9.09%.")


def test_a_name_the_user_typed_may_be_repeated(db, view):
    home = _name(view, "home_del_hmis")
    llm = FakeLlm([_query("c1", _change(view, "home_del_hmis")),
                   LlmReply(content=f"{home} fell 9.09%."),
                   LlmReply(content='{"complete": true, "missing": ""}')])
    reply = handle_message(db, SCOPE, f"By what % did {home} change?", client=llm)
    assert reply.text.startswith(f"{home} fell 9.09%.") and not llm.replies


def test_the_model_check_no_longer_judges_internal_names():
    from app.modules.agent import review
    assert "snake_case" not in review.REVIEW and "internal tables" not in review.REVIEW


def test_the_answer_is_marked_off_from_the_lookups(db, view):
    llm = FakeLlm([_query("c1", _change(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries fell 9.09%."),
                   LlmReply(content='{"complete": true, "missing": ""}')])
    handle_message(db, SCOPE, "By what % did home deliveries change?", client=llm)
    prompt = llm.calls[2][-1]["content"]
    assert "<answer>\nHome deliveries fell 9.09%.\n</answer>" in prompt
    assert "never shown to the user" in prompt


def test_a_figure_kept_for_another_year_is_given_not_refused():
    from app.modules.agent import review
    from app.modules.agent.graph import BASE_RULES
    assert "another year" in review.REVIEW and "another year" in BASE_RULES


# ---- 2026-12-09: a number worked out in the model's head is sent back to be queried ----

def test_a_number_not_in_the_results_is_worked_out_with_a_query(db, view, monkeypatch):
    # 4.85 people per household = population ÷ households, done by the model: the reply became a table
    monkeypatch.setattr(settings, "agent_review_answers", False)
    home, inst = _name(view, "home_del_hmis"), _name(view, "inst_del_hmis")
    totals = (f"SELECT SUM({home}) AS home, SUM({inst}) AS inst FROM hmis WHERE year = '2019-2020' "
              f"AND period = '{FULL}'")
    share = (f"SELECT ROUND(SUM({home}) * 100.0 / SUM({inst}), 1) AS share FROM hmis WHERE year = '2019-2020' "
             f"AND period = '{FULL}'")
    llm = FakeLlm([_query("c1", totals),
                   LlmReply(content="Home deliveries were 350, which is 24.1% of institutional ones."),
                   _query("c2", share),
                   LlmReply(content="Home deliveries were 350, which is 24.1% of institutional ones.")])
    reply = handle_message(db, SCOPE, "Home deliveries as a share of institutional deliveries?", client=llm)
    assert llm.tools_seen[2], "sent back with its tools"
    assert "24.1" in llm.calls[2][-1]["content"] and "query" in llm.calls[2][-1]["content"]
    assert reply.text.startswith("Home deliveries were 350, which is 24.1%")
    assert not llm.replies


def test_numbers_are_sent_back_to_be_queried_only_once(db, view, monkeypatch):
    monkeypatch.setattr(settings, "agent_review_answers", False)
    llm = FakeLlm([_query("c1", _by_year(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries were 999."),
                   LlmReply(content="Home deliveries were 998."),
                   LlmReply(content="Home deliveries were 997.")])
    reply = handle_message(db, SCOPE, "Home deliveries?", client=llm)
    assert llm.tools_seen[2] and llm.tools_seen[3] is None   # then the old rewrite, then tables
    assert "999" not in reply.text and "997" not in reply.text and not llm.replies


def test_a_formula_in_the_answer_counts_as_code():
    from app.modules.agent import review
    found = review.internal_names("Coverage is SUM(num) / SUM(den) * 100, so 105%.", "BCG over 100%?", [])
    assert found == ["SQL"]
    assert review.internal_names("Coverage is 105%.", "BCG over 100%?", []) == []


def test_sent_back_numbers_are_not_told_to_subtract_from_100():
    # "100 - x" was the example: non-workers became 100 - main workers (marginal workers forgotten)
    from app.modules.agent.graph import QUERY_THEM
    assert "100 -" not in QUERY_THEM


def test_rules_say_never_where_numbers_come_from():
    from app.modules.agent.graph import BASE_RULES
    assert "calculated as" in BASE_RULES


# ---- 2026-12-09: Meghalaya (an answer overruling its own query), Gujarat (guessed reasons) ----

def test_the_reviewer_sees_the_result_rows_and_checks_the_answer_against_them(db, view):
    llm = FakeLlm([_query("c1", _by_year(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries fell from 385 to 350."),
                   LlmReply(content='{"complete": true, "missing": ""}')])
    handle_message(db, SCOPE, "Did home deliveries fall?", client=llm)
    prompt = llm.calls[2][-1]["content"]
    assert "Results the answer must agree with" in prompt and "350" in prompt
    assert "contradict" in prompt


def test_the_reviewer_sends_back_reasons_and_extras_beside_not_included():
    from app.modules.agent import review
    assert "reasons" in review.REVIEW
    # 2026-12-14 (user): something the survey doesn't hold gets "not included", nothing else
    assert "closest" not in review.REVIEW and "isn't included in this survey" in review.REVIEW


def test_result_rows_for_the_reviewer_are_short():
    from app.modules.agent import review
    results = [{"rows": [{"state": f"S{i}", "value": i} for i in range(200)]}]
    text = review.result_rows(results)
    assert "S0" in text and "S199" not in text and len(text) <= review.ROWS_CHARS + 50


def test_internal_table_words_are_caught_unless_the_user_used_them():
    from app.modules.agent import review
    found = review.internal_names("The state figures table says 53 million; the web table sums 47 million.",
                                  "Compare Gujarat's ABHA accounts", [])
    assert found
    assert not review.internal_names("The state figures table says 53 million.",
                                     "Compare ABHA across both tables", [])


# ---- 2026-12-09: a second attempt after the check never ends worse than the first ----

def test_a_failed_second_attempt_keeps_the_first_checked_answer(db, view):
    # Kerala: a right 28.9% answer was sent back, the redo wandered, the user got raw tables
    llm = FakeLlm([_query("c1", _change(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries fell 9.09%."),
                   LlmReply(content='{"complete": false, "missing": "something"}'),
                   LlmReply(content="Home deliveries fell 77.7%."),     # not in the results
                   LlmReply(content="Home deliveries fell 77.7%."),     # still not, after being sent back
                   LlmReply(content="Home deliveries fell 77.7%.")])    # the rewrite fails too
    reply = handle_message(db, SCOPE, "By what % did home deliveries change?", client=llm)
    assert reply.text.startswith("Home deliveries fell 9.09%.") and "Here are the numbers" not in reply.text


def test_the_check_only_flags_clear_failures():
    from app.modules.agent import review
    assert "when unsure" in review.REVIEW.lower()


# ---- 2026-12-16 (branch review): the turn's time running out during a redo ----

def test_time_running_out_in_the_redo_keeps_the_first_checked_answer(db, view):
    from app.llm.client import LlmUnavailable
    first = _change(view, "home_del_hmis")
    llm = FakeLlm([_query("c1", first),
                   LlmReply(content="Home deliveries fell 9.09%."),
                   LlmReply(content='{"complete": false, "missing": "something"}'),
                   _query("c2", _by_year(view, "home_del_hmis")),
                   LlmUnavailable("The reply took too long.")])
    reply = handle_message(db, SCOPE, "By what % did home deliveries change?", client=llm)
    assert reply.text.startswith("Home deliveries fell 9.09%.")
    # how the answer was worked out is the first answer's, not the abandoned redo's
    assert [m["sql"] for m in reply.method] == [first]


def test_time_running_out_while_requerying_numbers_gives_the_tables(db, view, monkeypatch):
    from app.llm.client import LlmUnavailable
    monkeypatch.setattr(settings, "agent_review_answers", False)
    llm = FakeLlm([_query("c1", _by_year(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries were 999."),
                   LlmUnavailable("The reply took too long.")])
    reply = handle_message(db, SCOPE, "Home deliveries?", client=llm)
    assert "999" not in reply.text and "Here are the numbers" in reply.text


def test_time_running_out_in_the_rewrite_gives_the_tables(db, view, monkeypatch):
    from app.llm.client import LlmUnavailable
    monkeypatch.setattr(settings, "agent_review_answers", False)
    llm = FakeLlm([_query("c1", _by_year(view, "home_del_hmis")),
                   LlmReply(content="Home deliveries were 999."),
                   LlmReply(content="Home deliveries were 998."),   # sent back with tools: still wrong
                   LlmUnavailable("The reply took too long.")])     # the rewrite runs out of time
    reply = handle_message(db, SCOPE, "Home deliveries?", client=llm)
    assert "998" not in reply.text and "Here are the numbers" in reply.text
