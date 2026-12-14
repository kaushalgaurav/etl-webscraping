"""How Nima talks (user, 2026-12-09): like a knowledgeable person, not a query engine; the right
length; graceful with questions outside its scope; never technical (no tables, columns, queries,
feeds or reasoning about them); and when it can only show numbers, a clean table."""
from app.modules.agent import answers
from app.modules.agent.capabilities.etl import query_prompt
from app.modules.agent.graph import BASE_RULES


def test_rules_set_a_natural_voice_and_length():
    rules = BASE_RULES.lower()
    assert "colleague" in rules and "conversation" in rules
    assert "two to four sentences" in rules        # short by default
    assert "follow-up" in rules                     # a natural next step, sometimes


def test_rules_handle_small_talk_and_out_of_scope_warmly():
    rules = BASE_RULES.lower()
    assert "greeting" in rules or "thanks" in rules
    assert "out of scope" in rules or "outside what" in rules
    assert "suggest" in rules


def test_rules_forbid_technical_talk_to_the_user():
    rules = BASE_RULES.lower()
    for word in ("column", "table", "query", "feed"):
        assert word in rules
    assert "technical" in rules


def test_rules_say_not_included_without_extras_and_trust_a_tested_condition():
    # 2026-12-14 (user): something the survey doesn't hold gets a friendly "not included", nothing else
    missing_rule = BASE_RULES.lower().split("if the data doesn't have what was asked", 1)[1].split("\n- ", 1)[0]
    for rules in (missing_rule, query_prompt.RULES.lower(), query_prompt.NOT_IN_SURVEY.lower()):
        assert "closest" not in rules
        assert "not included in this survey" in rules
    assert "follow the \"not included\" rule" in BASE_RULES  # a data question is never "out of scope"
    assert "overrule" in query_prompt.RULES.lower()


def test_rules_say_how_to_look_for_anomalies():
    rules = query_prompt.RULES.lower()
    assert "anomal" in rules and "typical" in rules and "data error" in rules


def test_the_fallback_shows_only_the_rows_readably():
    result = {"summary": "Gujarat ABHA state vs districts", "method": {"explain": "x", "sql": "SELECT 1"},
              "columns": ["state_value", "districts_sum", "share"], "total_rows": 1, "truncated": False,
              "rows": [{"state_value": 53362799.0, "districts_sum": 47111587.0, "share": 88.28467}],
              "cautions": ["a caution"]}
    text = answers.tables([result])
    assert "53,362,799" in text and "47,111,587" in text and "88.3" in text
    assert "District sum" in text or "Districts sum" in text
    for noise in ("total_rows", "truncated", "| field | value |", "SELECT", "districts_sum"):
        assert noise not in text
