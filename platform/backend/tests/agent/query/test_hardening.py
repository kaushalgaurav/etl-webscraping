"""Production-hardening questions (L4–L6, 2026-12-09): each test pins one general fix."""
import pandas as pd
import pytest

from app.modules.agent.capabilities.etl import query_tools
from app.modules.agent.query import checks, hygiene
from app.modules.agent.query.engine import QueryRefused
from app.modules.agent.query.view import ViewFigure, build_view
from app.modules.agent.scope import AgentScope
from tests.agent.query.helpers import context, merged

SCOPE = AgentScope(partner_id=3, user_id="u", survey_id=9501)
FULL = "Full year (Apr–Mar)"
WHEN = f"year = '2019-2020' AND period = '{FULL}'"


def _fig(view, column):
    return next(f for f in view.figures if f.column == column)


@pytest.fixture
def view(monkeypatch):
    v = build_view(context())
    monkeypatch.setattr(query_tools, "get_view", lambda db, sid: v)
    return v


# ---- 1. finding figures: near matches and the data's own column ids (L5-05, L5-06) ----

def _figures(*rows):
    from types import SimpleNamespace
    return SimpleNamespace(figures=[ViewFigure(name=n, table="hmis", column=c, label=l, unit="", kind="count",
                                               combine="sum", source="HMIS", years=[], definition="")
                                    for n, c, l in rows])


def test_search_shows_near_matches_after_exact_ones():
    # "Measles vaccine" hid "Number of Infants given Measles" (no word "vaccine"): L5-05
    view = _figures(("mr2", "mr2_hmis", "No of children given Measles Rubella Vaccine 2nd dose"),
                    ("infants_given_measles", "measles_hmis", "Number of Infants given Measles"),
                    ("opd", "opd_hmis", "OPD (Allopathic)"))
    found = [f.name for f in query_tools._matches(view, "Measles vaccine")]
    assert found[:2] == ["mr2", "infants_given_measles"] and "opd" not in found


def test_search_finds_a_figure_by_its_original_column_id():
    # "pct_csec_pvt_hmis" found nothing: the label says "C-sections ... Private" (L5-06)
    view = _figures(("pct_c_sections_private", "pct_csec_pvt_hmis", "% C-sections conducted at Private facilities"),
                    ("pct_c_sections_public", "pct_csec_public_hmis", "% C-sections conducted at public facilities"))
    assert [f.name for f in query_tools._matches(view, "pct_csec_pvt_hmis")][0] == "pct_c_sections_private"
    assert query_tools._matches(view, "csec")


# ---- 4. most districts not reporting (L5-03) ----

def test_a_figure_most_districts_leave_empty_gets_a_caution():
    df = merged()
    df["pct_hiv_pos_hmis"] = None
    df.loc[df["district_name_hmis"] == "Patna", "pct_hiv_pos_hmis"] = 0.4
    view = build_view(context(df))
    assert "only 1 of 3 districts" in (_fig(view, "pct_hiv_pos_hmis").caution or "")
    assert _fig(view, "home_del_hmis").caution is None


# ---- 5. a "%" whose values are mostly over 100 is a count (L4-05: HFR "%" = facility counts) ----

def test_a_percentage_mostly_over_100_is_named_a_count():
    f = ViewFigure(name="x", table="web", column="x", label="% Verified Health Facilities · HFR Total",
                   unit="%", kind="rate", combine="", source="Website", years=["2026-2027"], definition="")
    tables = {"web": pd.DataFrame({"x": [300.0, 664.0, 2593.0, 80.0, 450.0]})}
    assert "percentage" in (hygiene.name_caution(f, tables) or "")
    tables = {"web": pd.DataFrame({"x": [30.0, 64.0, 104.0, 80.0, 45.0]})}
    assert hygiene.name_caution(f, tables) is None
    # HMIS coverage often runs a little over 100% (BCG 105%, Measles 111%): still a percentage
    tables = {"web": pd.DataFrame({"x": [105.0, 111.0, 98.0, 120.0, 103.0]})}
    assert hygiene.name_caution(f, tables) is None


# ---- 7. rankings resting on tiny numbers (L5-01: 0% from 35 babies weighed) ----

def test_a_ranking_names_places_with_a_small_base(view, monkeypatch):
    monkeypatch.setattr(checks, "SMALL_BASE", 400)
    home = _fig(view, "pct_home_del_hmis").name
    out = query_tools.run_query(None, SCOPE, {"sql": f"SELECT state, district, {home} FROM hmis WHERE {WHEN} "
                                                     f"ORDER BY {home} LIMIT 3", "explain": "lowest home"})
    small = " ".join(c for c in out.get("cautions", []) if "small" in c)
    assert "Nalanda" in small and "300" in small and "Patna" not in small


# ---- 9a. correlations leave out impossible values like rankings do ----

def test_a_correlation_on_a_flagged_figure_needs_the_flag(view):
    inst = _fig(view, "pct_inst_del_hmis")
    home = _fig(view, "pct_home_del_hmis").name
    with pytest.raises(QueryRefused, match=inst.flag_column):
        checks.check(view, f"SELECT CORR({inst.name}, {home}) FROM hmis WHERE {WHEN}")
    checks.check(view, f"SELECT CORR({inst.name}, {home}) FROM hmis WHERE {WHEN} AND {inst.flag_column} IS NULL")


# ---- 9b. a share of a known base gets a true total (infant deaths by cause) ----

def test_a_share_of_a_counted_base_is_totalled_through_the_base():
    df = merged()
    deaths = {"Patna": 100.0, "Gaya": 20.0, "Nalanda": 10.0}
    df["infant_deaths_hmis"] = df["district_name_hmis"].map(deaths)
    df["pct_idth_asphyxia_hmis"] = df["district_name_hmis"].map({"Patna": 10.0, "Gaya": 50.0, "Nalanda": 20.0})
    view = build_view(context(df))
    share = _fig(view, "pct_idth_asphyxia_hmis")
    assert share.combine.startswith(f"SUM({share.name}_num) / SUM({share.name}_den)")
    hmis = view.tables["hmis"]
    rows = hmis[(hmis["year"] == "2019-2020") & (hmis["period"] == FULL)]
    total = rows[f"{share.name}_num"].sum() / rows[f"{share.name}_den"].sum() * 100
    assert total == pytest.approx((10 + 10 + 2) / 130 * 100)   # not the average 26.7
    with pytest.raises(QueryRefused):
        checks.check(view, f"SELECT AVG({share.name}) FROM hmis WHERE {WHEN}")


def test_no_base_is_guessed_when_the_label_names_none():
    df = merged()
    df["pct_hiv_pos_hmis"] = 0.5   # "to Total Tested": no count figure of that name here
    view = build_view(context(df))
    assert _fig(view, "pct_hiv_pos_hmis").combine == "average of districts only (no true total)"


# ---- 3 and 8: wording the model reads ----

def test_run_search_is_for_refresh_questions_only():
    from app.modules.agent.capabilities.etl.tools import OTHER
    search = next(t for t in OTHER if t.name == "search_runs")
    assert "only" in search.description.lower() and "refresh" in search.description.lower()


def test_rules_cover_wide_tables_system_fields_links_and_parts():
    from app.modules.agent.capabilities.etl import query_prompt
    rules = query_prompt.RULES
    assert "one column per figure" in rules
    assert "bookkeeping" in rules
    assert "CORR" in rules and "NTILE" in rules
    assert "parts of a whole" in rules.lower()


# ---- 2026-12-09 (b) production eval suite ----

def _cautions(sql):
    out = query_tools.run_query(None, SCOPE, {"sql": sql, "explain": "x"})
    assert "error" not in out, out.get("error")
    return " ".join(out.get("cautions", []))


def _wording(sql):
    out = query_tools.run_query(None, SCOPE, {"sql": sql, "explain": "x"})
    assert "error" not in out, out.get("error")
    return " ".join(out.get("wording", [])), " ".join(out.get("cautions", []))


def test_a_share_or_change_of_counts_is_a_percent_not_points(view):
    # "AYUSH OPD rose by 0.98 percentage points"; "dropout 2.0 percentage points" (both counts).
    # A note on wording, not a caution for the user (it was repeated to users as one)
    home, inst = _fig(view, "home_del_hmis").name, _fig(view, "inst_del_hmis").name
    wording, cautions = _wording(f"SELECT SUM({home}) * 100.0 / SUM({inst}) AS share FROM hmis WHERE {WHEN}")
    assert "percentage points" in wording and "percentage points" not in cautions
    assert "percentage points" not in _wording(f"SELECT SUM({home}) AS n FROM hmis WHERE {WHEN}")[0]
    rate = _fig(view, "pct_home_del_hmis").name
    assert "percentage points" not in _wording(f"SELECT SUM({rate}_num) / SUM({rate}_den) * 100 AS r FROM hmis WHERE {WHEN}")[0]


def test_a_state_value_that_includes_an_impossible_district_says_so(view):
    # Sikkim's hysterectomy share 58.8% = East District's 212 of 79 operations (268%) included
    inst = _fig(view, "pct_inst_del_hmis")
    said = _cautions(f"SELECT state, SUM({inst.name}_num) / SUM({inst.name}_den) * 100 AS r FROM hmis "
                     f"WHERE {WHEN} GROUP BY state ORDER BY r DESC")
    assert "Patna" in said and "Without" in said


def test_over_100_on_a_worked_out_total_is_noticed(view):
    rate = _fig(view, "pct_inst_del_hmis").name
    said = _cautions(f"SELECT district, SUM({rate}_num) / SUM({rate}_den) * 100 AS r FROM hmis WHERE {WHEN} "
                     f"GROUP BY district HAVING SUM({rate}_num) / SUM({rate}_den) * 100 > 100")
    assert "other districts" in said


def test_values_over_100_percent_come_with_their_usual_reasons(view):
    # 410 of 609 districts over 100% BCG were called "recording problems"
    inst = _fig(view, "pct_inst_del_hmis")
    said = _cautions(f"SELECT district, {inst.name} FROM hmis WHERE {WHEN} AND {inst.flag_column} IS NOT NULL")
    assert "other districts" in said
    said = _cautions(f"SELECT COUNT(*) AS n FROM hmis WHERE {WHEN} AND {inst.name} > 100")
    assert "other districts" in said
    assert "other districts" not in _cautions(f"SELECT district, {inst.name} FROM hmis WHERE {WHEN} AND {inst.flag_column} IS NULL")


def test_a_ranking_on_a_hand_made_ratio_names_small_bases(view, monkeypatch):
    # Lawngtlai: 5 deaths from 53 tubectomies = "94.3 per 1,000", top of the list
    monkeypatch.setattr(checks, "SMALL_BASE", 400)
    home, inst = _fig(view, "home_del_hmis").name, _fig(view, "inst_del_hmis").name
    said = _cautions(f"SELECT state, district, {home} * 1000.0 / NULLIF({inst}, 0) AS per_1000 FROM hmis "
                     f"WHERE {WHEN} AND {inst} > 0 ORDER BY per_1000 DESC LIMIT 3")
    assert "Nalanda" in said and "Gaya" in said and "Patna" not in said and "250" in said


def test_run_history_search_is_offered_only_for_questions_about_runs(monkeypatch):
    from app.core.config import settings
    from app.modules.agent.capabilities.etl import tools
    monkeypatch.setattr(settings, "agent_data_tools", "query")
    assert "search_runs" not in {t.name for t in tools.tools_now("Compare Penta-1 and Penta-3 doses")}
    assert "search_runs" in {t.name for t in tools.tools_now("When did the last refresh run, and did it fail?")}
    assert "search_runs" in {t.name for t in tools.tools_now(None)}
    # "without failing on zero-tubectomy districts" is no question about runs (REC-03)
    assert "search_runs" not in {t.name for t in tools.tools_now(
        "Calculate the death rate without failing on zero districts, and show errors or warnings in the data")}
    assert "search_runs" in {t.name for t in tools.tools_now("Why did the last run fail?")}
    monkeypatch.setattr(settings, "agent_data_tools", "lookups")
    assert "search_runs" in {t.name for t in tools.tools_now("Compare Penta-1 and Penta-3 doses")}


def test_a_base_of_at_least_100_cases_is_not_a_value_over_100_percent(view):
    rate = _fig(view, "pct_home_del_hmis").name
    said = _cautions(f"SELECT district, {rate} FROM hmis WHERE {WHEN} AND {rate}_den >= 100 ORDER BY {rate} DESC")
    assert "other districts" not in said


# ---- 2026-12-09 (c) Gujarat: a district sum compared with the state's own value ----

@pytest.fixture
def live_view(monkeypatch):
    from tests.agent.query.helpers import state_rows
    df = merged()
    df.loc[df["web_district_name"] == "Nalanda", "web_cards_ayushman_cards"] = None
    sdf = state_rows()
    sdf["web_cards_ayushman_cards"] = 999.0
    v = build_view(context(df, state_df=sdf))
    monkeypatch.setattr(query_tools, "get_view", lambda db, sid: v)
    return v


def _cards(view):
    return _fig(view, "web_cards_ayushman_cards").name


def test_a_district_sum_beside_the_state_s_own_value_may_be_run(live_view):
    cards = _cards(live_view)
    checks.check(live_view, f"SELECT (SELECT value FROM state_figures WHERE figure = '{cards}' AND state = 'Bihar') "
                            f"AS state_value, SUM({cards}) AS districts_sum FROM web WHERE state = 'Bihar'")
    with pytest.raises(QueryRefused, match="compare"):
        checks.check(live_view, f"SELECT SUM({cards}) FROM web WHERE state = 'Bihar'")


def test_the_district_sum_says_how_many_districts_the_source_lists(live_view):
    cards = _cards(live_view)
    said = _cautions(f"SELECT (SELECT value FROM state_figures WHERE figure = '{cards}' AND state = 'Bihar') "
                     f"AS state_value, SUM({cards}) AS districts_sum FROM web WHERE state = 'Bihar'")
    assert "2 districts" in said and "3" in said and "Bihar" in said and "rounding" in said


def test_the_listed_districts_note_gives_the_gap_and_its_reason(live_view):
    # "only 25 of 26 districts" alone made Nima blame the whole gap on one small district
    cards = _cards(live_view)
    said = _cautions(f"SELECT (SELECT value FROM state_figures WHERE figure = '{cards}' AND state = 'Bihar') "
                     f"AS state_value, SUM({cards}) AS districts_sum FROM web WHERE state = 'Bihar'")
    districts = live_view.tables["web"]
    listed = districts.loc[districts["state"] == "Bihar", cards].sum()
    assert f"{999 - listed:,.0f}" in said and "created since 2011" in said


def test_an_empty_result_from_a_condition_is_not_missing_data(view):
    # Rajasthan: "no district far from the typical one" was read as "no district data"
    home = _fig(view, "home_del_hmis").name
    out = query_tools.run_query(None, SCOPE, {"sql": f"SELECT district, {home} FROM hmis WHERE {WHEN} "
                                                     f"AND {home} > 1000000", "explain": "outliers"})
    assert out["rows"] == [] and "met" in out["note"] and "not missing data" in out["note"]
    out = query_tools.run_query(None, SCOPE, {"sql": f"SELECT district, {home} FROM hmis WHERE {WHEN} "
                                                     "AND district = 'Nowhere'", "explain": "one place"})
    assert "not missing data" not in out["note"]
