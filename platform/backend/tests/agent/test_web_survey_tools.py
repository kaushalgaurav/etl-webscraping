"""The assistant on a survey merged by hand from website figures only (no Census,
no HMIS, no refresh run yet): it must still see, list and add up its columns."""
import pandas as pd
import pytest

from app.models import Dataset
from app.modules.agent.capabilities.etl import CAPABILITY
from app.modules.agent.scope import AgentScope
from app.modules.merging import survey, web_join
from app.modules.merging.schema import DASHBOARD_TABLE

ABHA = "web_abhas_created_ayushman_bharat_health_accounts_abha"
CARDS = "web_ayushman_cards_created_ayushman_cards_created"
LABELS = {ABHA: "ABHAs Created · Ayushman Bharat Health Accounts (ABHA)",
          CARDS: "Ayushman Cards Created"}


def scope(survey_id):
    return AgentScope(partner_id=3, user_id="u1", survey_id=survey_id)


def tool(name):
    return next(t for t in CAPABILITY.tools if t.name == name)


def merged(survey_id):
    """Like a hand-merged ABDM/NHA survey: one row per district per year; the shared
    table's HMIS columns are present but empty."""
    rows = []
    for year, scale in (("2025-2026", 1), ("2026-2027", 2)):
        for uid, district, state, abha in ((101, "Patna", "Bihar", 100), (102, "Gaya", "Bihar", 50),
                                           (701, "Shillong", "Meghalaya", 10)):
            rows.append({"unique_id": uid, "year": year, "web_state_name": state,
                         "web_district_name": district, ABHA: abha * scale, CARDS: abha,
                         "report_year_hmis": None, "period_hmis": None, "inst_del_hmis": None,
                         "_dataset_id": "m1", "survey_id": survey_id})
    return pd.DataFrame(rows)


@pytest.fixture
def web_survey(db, monkeypatch):
    survey_id = 2301
    monkeypatch.setattr(survey, "load_dashboard", lambda db_, sid=None: merged(survey_id))
    monkeypatch.setattr(web_join, "column_labels",
                        lambda db_, sid, cols: {c: l for c, l in LABELS.items() if c in set(cols)})
    db.add(Dataset(name="merge", stage="master", connector="merge", survey_id=survey_id,
                   table_name=DASHBOARD_TABLE))
    db.commit()
    return survey_id


def test_find_indicator_sees_columns_of_a_survey_never_refreshed(db, web_survey):
    found = tool("find_indicator").handler(db, scope(web_survey), {"text": "ABHA"})
    top = found["matches"][0]
    assert top["column"] == ABHA and top["in_this_survey"] is True
    assert "Ayushman Bharat Health Accounts" in top["text"]


def test_list_columns_lists_every_figure_with_its_readable_name(db, web_survey):
    listed = tool("list_columns").handler(db, scope(web_survey), {})
    by_column = {c["column"]: c for c in listed["columns"]}
    assert set(by_column) == {ABHA, CARDS}  # empty HMIS columns and ids left out
    assert by_column[CARDS]["name"].startswith("Ayushman Cards Created")
    assert by_column[ABHA]["source"] == "web"


def test_column_index_follows_a_new_merge(db, web_survey, monkeypatch):
    tool("list_columns").handler(db, scope(web_survey), {})
    newer = merged(web_survey).drop(columns=[CARDS])
    monkeypatch.setattr(survey, "load_dashboard", lambda db_, sid=None: newer)
    db.add(Dataset(name="merge 2", stage="master", connector="merge", survey_id=web_survey,
                   table_name=DASHBOARD_TABLE))
    db.commit()
    listed = tool("list_columns").handler(db, scope(web_survey), {})
    assert [c["column"] for c in listed["columns"]] == [ABHA]


def test_aggregate_a_website_figure_takes_the_latest_year(db, web_survey):
    total = tool("aggregate").handler(db, scope(web_survey), {"column": ABHA})
    assert total["period"] == "2026-2027"
    assert total["overall"][ABHA]["value"] == 320


def test_aggregate_a_website_figure_by_state_for_a_chosen_year(db, web_survey):
    out = tool("aggregate").handler(db, scope(web_survey),
                                    {"column": ABHA, "group_by": "state", "period": "2025-2026"})
    values = {tuple(g["key"].values())[0]: g["kpis"][ABHA]["value"] for g in out["groups"]}
    assert values == {"Bihar": 150, "Meghalaya": 10}
    with pytest.raises(Exception, match="Unknown period"):
        tool("aggregate").handler(db, scope(web_survey), {"column": ABHA, "period": "1999-2000"})


def test_aggregate_a_website_figure_by_district_names_the_district(db, web_survey):
    out = tool("aggregate").handler(db, scope(web_survey), {"column": ABHA, "group_by": "district"})
    names = sorted(g["labels"]["name"] for g in out["groups"])
    assert names == ["Gaya", "Patna", "Shillong"]


def test_aggregate_limited_to_one_state_ignores_letter_case(db, web_survey):
    out = tool("aggregate").handler(db, scope(web_survey),
                                    {"column": ABHA, "group_by": "district", "state": "meghalaya"})
    assert [g["labels"]["name"] for g in out["groups"]] == ["Shillong"]
    assert out["overall"][ABHA]["value"] == 20
    with pytest.raises(Exception, match="Unknown state"):
        tool("aggregate").handler(db, scope(web_survey), {"column": ABHA, "state": "Atlantis"})


def _state_figures(monkeypatch):
    """The source's own state figures, as dashboard_state gives them."""
    from app.modules.kpi import service as kpi_service

    def fake(db, survey_id, kpis, group_by, year, district_columns=None):
        if kpis[0]["numerator"] != ABHA or kpis[0].get("denominator"):
            return {}
        if group_by and group_by[0] == "district":
            return {}
        groups = ([{"state_id": 10, "state_name": "Bihar", "value": 900.0},
                   {"state_id": 17, "state_name": "Meghalaya", "value": 100.0}]
                  if group_by else [])  # like kpi_values: no grouping, no per-state list
        return {ABHA: {"year": "2026-2027", "kind": "count", "note": None,
                       "overall": {"value": 1000.0, "note": "sum of states"}, "groups": groups}}
    monkeypatch.setattr(kpi_service.state_dashboard, "kpi_values", fake)


def test_a_state_figure_comes_from_the_sources_own_state_values(db, web_survey, monkeypatch):
    _state_figures(monkeypatch)
    out = tool("aggregate").handler(db, scope(web_survey), {"column": ABHA, "state": "bihar"})
    assert out["overall"][ABHA]["value"] == 900.0 and "own state figure" in out["note"]
    by_state = tool("aggregate").handler(db, scope(web_survey), {"column": ABHA, "group_by": "state"})
    assert {g["state"]: g["value"] for g in by_state["groups"]} == {"Bihar": 900.0, "Meghalaya": 100.0}
    india = tool("aggregate").handler(db, scope(web_survey), {"column": ABHA})
    assert india["overall"][ABHA]["value"] == 1000.0


def test_a_rate_is_a_ratio_of_sums(db, web_survey):
    out = tool("aggregate").handler(db, scope(web_survey),
                                    {"column": ABHA, "denominator": CARDS, "scale": 100})
    assert out["overall"][ABHA]["value"] == pytest.approx(200.0)
    assert "per 100" in out["summary"] or "%" in out["summary"]


def test_one_district_by_name(db, web_survey):
    out = tool("aggregate").handler(db, scope(web_survey), {"column": ABHA, "district": "shillong"})
    assert out["overall"][ABHA]["value"] == 20
    with pytest.raises(Exception, match="Unknown district"):
        tool("aggregate").handler(db, scope(web_survey), {"column": ABHA, "district": "Atlantis"})


def test_list_columns_can_be_narrowed(db, web_survey):
    listed = tool("list_columns").handler(db, scope(web_survey), {"text": "cards"})
    assert [c["column"] for c in listed["columns"]] == [CARDS]
    assert listed["by_source"] == {"web": 2}
    assert tool("list_columns").handler(db, scope(web_survey), {"source": "census"})["columns"] == []


def test_list_columns_text_matches_word_stems(db, web_survey):
    # "accounts created" finds "...Health Accounts (ABHA)": each word compared on its stem.
    listed = tool("list_columns").handler(db, scope(web_survey), {"text": "account"})
    assert [c["column"] for c in listed["columns"]] == [ABHA]
    assert tool("list_columns").handler(db, scope(web_survey), {"text": "ayushman cards"})["columns"][0]["column"] == CARDS
