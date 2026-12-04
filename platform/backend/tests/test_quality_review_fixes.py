"""Fixes from the final review of the analysis quality pass (2026-12-02)."""
from datetime import datetime, timezone

import pandas as pd
import pytest

from app.constants import indicator_dictionary as dictionary
from app.models import WebTable
from app.modules.agent.capabilities.etl import figures as etl_figures
from app.modules.agent.capabilities.etl import tools as etl_tools
from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.summary import Context, build
from app.modules.dashboard_report.webinfo import WebInfo
from app.modules.web_warehouse import unmatched

from tests.agent.test_etl_capability import scope, tool
from tests.web_warehouse.helpers import new_survey

AS_OF = datetime(2026, 12, 2, tzinfo=timezone.utc)
PLACES = ((176, "East Khasi Hills"), (175, "Ribhoi"), (171, "West Garo Hills"))


def info(table_id, kind="count"):
    return WebInfo(table_id=table_id, table_name="t", site="dash.example.in", figure="x", kind=kind,
                   admin_kind=False, undated=True, as_of=AS_OF)


def frame(columns: dict[str, list[float]]) -> pd.DataFrame:
    rows = []
    for i, (uid, name) in enumerate(PLACES):
        rows.append({"unique_id": uid, "web_state_name": "Meghalaya", "web_district_name": name,
                     "year": "2026-2027", **{c: v[i] for c, v in columns.items()}})
    return fr.prepare(pd.DataFrame(rows))


def catalog(columns: dict[str, list[float]], labels: dict[str, str], table_ids: dict[str, int] | None = None):
    table_ids = table_ids or {}
    return figs.catalog(frame(columns), web_labels=labels,
                        web_info={c: info(table_ids.get(c, 1)) for c in columns})


def by_id(figures, fid):
    return next((f for f in figures if f.id == fid), None)


# --- 1. a rate's base ---------------------------------------------------------------

HR, AGE, EXP = "web_expected_deliveries_high_risk", "web_expected_deliveries_age_35", "web_expected_deliveries_expected"


def test_sub_figure_does_not_take_its_tables_concept():
    figures = catalog({HR: [50, 20, 10], AGE: [3, 2, 1], EXP: [100, 40, 20]},
                      {HR: "Expected Deliveries · High Risk",
                       AGE: "Expected Deliveries · Pregnancy Status wise ANCs · Age > 35",
                       EXP: "Expected Deliveries · Expected deliveries"})
    assert by_id(figures, AGE).concept != "deliveries_expected"
    assert by_id(figures, "rate_high_risk_share__1").spec["denominator"] == EXP


REG1, REG2, REGALL = ("web_registrations_reg_tri_1st", "web_registrations_reg_2nd",
                      "web_registrations_all_trimesters")


def test_base_is_the_largest_total_not_the_shortest_name():
    figures = catalog({REG1: [10, 10, 10], REG2: [30, 30, 30], REGALL: [100, 100, 100]},
                      {REG1: "Registrations · Registrations trimester 1st",
                       REG2: "Registrations · Registrations 2nd",
                       REGALL: "Registrations · Registrations all trimesters"})
    assert by_id(figures, "rate_first_trimester_registration_share__1").spec["denominator"] == REGALL


def test_no_share_over_a_base_smaller_than_its_part():
    figures = catalog({HR: [50, 20, 10], EXP: [10, 4, 2]},
                      {HR: "Expected Deliveries · High Risk", EXP: "Expected Deliveries · Expected deliveries"})
    assert by_id(figures, "rate_high_risk_share__1") is None


@pytest.mark.parametrize("name", ["C-section deliveries", "Private deliveries", "Public facility deliveries",
                                  "Home deliveries"])
def test_qualified_deliveries_are_not_all_deliveries(name):
    concept = dictionary.match(name)
    assert concept is None or concept.id != "deliveries_total"


@pytest.mark.parametrize("name", ["Deliveries", "Total deliveries", "Reported deliveries", "No. of deliveries"])
def test_plain_deliveries_are_all_deliveries(name):
    assert dictionary.match(name).id == "deliveries_total"


def test_institutional_deliveries_keep_their_concept():
    assert dictionary.match("Institutional deliveries").id == "deliveries_institutional"


# --- 3. rate words in a table name -------------------------------------------------

def test_rate_words_in_the_table_name_do_not_make_counts_rates():
    cards = "web_ayushman_card_coverage_cards_created"
    figures = catalog({cards: [5, 6, 7]}, {cards: "Ayushman card coverage · Cards created"})
    f = by_id(figures, cards)
    assert f.kind == "count" and f.spec["aggregation"] == "sum"


def test_rate_words_in_the_figure_name_still_make_rates():
    pct = "web_coverage_pct_covered"
    figures = catalog({pct: [50, 60, 70]}, {pct: "Coverage · % covered"})
    assert by_id(figures, pct).kind == "rate"


# --- 4. derived rate and the sources' own state figures ------------------------------

MAT, DEL = "web_maternal_deaths_maternal_deaths", "web_deliveries_deliveries"
RATE = "rate_maternal_deaths_per_1000_deliveries__1"


def _state_ctx() -> Context:
    df = frame({MAT: [30.0, 20.0, 5.0], DEL: [9000.0, 2000.0, 1000.0]})
    state_df = pd.DataFrame([{"state_id": 18, "state_name": "Assam", "year": "2026-2027", MAT: 50.0},
                             {"state_id": 17, "state_name": "Meghalaya", "year": "2026-2027", MAT: 61.0}])
    state_df[fr.STATE] = state_df["state_name"].map(fr.canonical_state)
    figures = figs.catalog(df, state_df, web_labels={MAT: "Maternal deaths", DEL: "Deliveries"},
                           web_info={MAT: info(1), DEL: info(2)})
    return Context(survey_id=1, df=df, state_df=state_df, figures=figures, slices=fr.slices(df),
                   sources=fr.sources(df), dims=fr.dimensions(df), filled=set(df.columns[df.notna().any()]))


def test_derived_rate_ignores_its_numerators_state_figures():
    ctx = _state_ctx()
    state = build(ctx, None, "Meghalaya", [RATE], RATE)
    assert state["cards"][0]["value"] == pytest.approx(55 / 12000 * 1000, abs=1e-2)
    india = build(ctx, None, None, [RATE], RATE)
    assert all(g["value"] != 50 for g in india["groups"])


# --- 5. assistant: a count grouped by state with the source's own state figures --------

def test_grouped_count_with_state_rows_does_not_crash(db, monkeypatch):
    ctx = _state_ctx()
    monkeypatch.setattr(etl_figures, "survey_figures", lambda db_, sid: ctx.by_id)

    def fake(db_, scope_, args, derived):
        rows = [{"state": "Assam", "value": 50.0}, {"state": "Meghalaya", "value": 61.0}]
        return {"summary": f"sum of {args['column']} by state, 2026-2027", "overall": {}, "groups": rows}
    monkeypatch.setattr(etl_tools, "_aggregate", fake)
    out = tool("aggregate").handler(db, scope(1), {"column": MAT, "group_by": "state"})
    assert {r["name"] for r in out["groups"]} == {"Assam", "Meghalaya"}


# --- 6. unrecognised places: district lists only, in the report's state ----------------

def _table(db, s, name, level, summary, template=None):
    t = WebTable(survey_id=s, name=name, page_url="https://dash.example.in/x",
                 source_locator={"source": "feed", "n": name}, kind="feed", level=level,
                 template=template or {}, match_summary=summary)
    db.add(t)
    db.commit()
    return t


def test_state_feed_drops_are_not_districts(db):
    s = new_survey()
    _table(db, s, "A", "state", {"dropped": ["Ladakh", "Others"]})
    _table(db, s, "B", "district", {"dropped": ["Gotham", "Unknown"]}, {"state_id": 17})
    assert [u["name"] for u in unmatched.unmatched_places(db, s)] == ["Gotham"]


def test_unrecognised_places_only_in_their_own_state():
    ctx = _state_ctx()
    ctx.unmatched = [{"name": "Gotham", "state": "Meghalaya"}, {"name": "Atlantis", "state": "Assam"},
                     {"name": "Nowhere", "state": None}]
    assert build(ctx, None, "Meghalaya", [MAT], MAT)["meta"]["unmatched"] == ["Gotham", "Nowhere"]
    assert build(ctx, None, None, [MAT], MAT)["meta"]["unmatched"] == ["Atlantis", "Gotham", "Nowhere"]


# --- 8. names stay distinct -----------------------------------------------------------

def test_copy_tables_keep_distinct_names():
    a = "web_registrations_active_mother_distribution_x"
    b = "web_registrations_active_mother_distribution_2_x"
    figures = catalog({a: [1, 2, 3], b: [4, 5, 6]},
                      {a: "Registrations · Active Mother Distribution · X",
                       b: "Registrations · Active Mother Distribution (2) · X"}, {a: 1, b: 2})
    assert by_id(figures, a).label != by_id(figures, b).label


def test_derived_rates_from_two_copy_tables_keep_distinct_names():
    mat2, del2 = "web_maternal_deaths_2_maternal_deaths", "web_deliveries_2_deliveries"
    figures = catalog({MAT: [1, 2, 3], DEL: [100, 100, 100], mat2: [2, 2, 2], del2: [200, 200, 200]},
                      {MAT: "Maternal deaths", DEL: "Deliveries", mat2: "Maternal deaths (2)", del2: "Deliveries (2)"},
                      {MAT: 1, DEL: 1, mat2: 2, del2: 2})
    labels = [f.label for f in figures if f.derived]
    assert len(labels) == 2 and len(set(labels)) == 2


# --- 12. serial numbers, codes and coordinates are not figures -------------------------

@pytest.mark.parametrize("column", ["web_facilities_district_code", "web_facilities_s_no", "web_facilities_sl_no",
                                    "web_facilities_latitude", "web_facilities_longitude", "web_facilities_pincode"])
def test_website_serials_codes_and_coordinates_are_skipped(column):
    assert figs._skip(column)


def test_website_id_totals_are_still_figures():
    assert not figs._skip("web_pregnancy_pregnancy_id")


# --- 9b. the assistant survives a report-side error -----------------------------------------

def test_survey_figures_survives_any_report_error(db, monkeypatch):
    from app.modules.dashboard_report import service

    def boom(db_, sid):
        raise RuntimeError("report side broke")
    monkeypatch.setattr(service, "load_context", boom)
    assert etl_figures.survey_figures(db, 1) == {}
