"""A survey without Census (or HMIS) data: Nima is told so, instead of being told `places` holds
Census figures (2026-12-14: a Website-only survey asked "total population of India, Census 2011"
was answered "the places table includes 571 districts", then a table with one district's id)."""
import pytest

from app.modules.agent.capabilities.etl import query_prompt, query_tools
from app.modules.agent.query.view import build_view
from app.modules.agent.scope import AgentScope
from tests.agent.query.helpers import context, merged

SCOPE = AgentScope(partner_id=3, user_id="u1", survey_id=9501)
WEB_ONLY = ["unique_id", "year", "survey_id", "_dataset_id", "web_state_name", "web_district_name",
            "web_cards_ayushman_cards"]


@pytest.fixture
def web_only(monkeypatch):
    df = merged()
    v = build_view(context(df[df["year"] == "2026-2027"][WEB_ONLY]))
    monkeypatch.setattr(query_tools, "get_view", lambda db, sid: v)
    return v


@pytest.fixture
def full(monkeypatch):
    v = build_view(context())
    monkeypatch.setattr(query_tools, "get_view", lambda db, sid: v)
    return v


def test_the_instructions_say_census_and_hmis_are_not_in_the_survey(web_only):
    text = f"{query_prompt.rules(web_only)}\n{query_prompt.data_line(web_only)}"
    assert "Census 2011 figures and Census" not in text   # places holds no Census here
    assert "places: one row per district (state, district, district_id) only" in text
    assert "Not in this survey: Census 2011" in text
    assert "HMIS" in text.split("Not in this survey:", 1)[1]
    assert "never from memory" in text
    assert "closest" not in text.split("Not in this survey:", 1)[1]


def test_a_search_for_a_census_figure_says_census_is_not_in_the_survey(db, web_only):
    out = query_tools.describe_data(db, SCOPE, {"text": "population"})
    assert "Census 2011" in out["not_in_survey"]
    assert "HMIS" in out["not_in_survey"]


def test_a_survey_with_every_source_has_no_such_note(db, full):
    text = f"{query_prompt.rules(full)}\n{query_prompt.data_line(full)}"
    assert "Not in this survey" not in text
    assert "Census 2011 figures and Census" in text
    assert "not_in_survey" not in query_tools.describe_data(db, SCOPE, {"text": "population"})
