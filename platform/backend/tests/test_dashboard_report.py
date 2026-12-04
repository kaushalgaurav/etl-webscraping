"""State reports: cards, previous values, insights, PDFs, endpoints.

The frames are small and hand-made so every expected number can be checked by
hand. Places use real crosswalk ids (Patna 1028, Gaya 1034, Thrissur 327).
"""
import time

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import fmt
from app.modules.dashboard_report import geo
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report import pdf
from app.modules.dashboard_report.summary import Context, SummaryError, build

from tests.web_warehouse.helpers import new_survey
from tests.web_warehouse.test_merge import COL, merged, web

client = TestClient(app)
PATNA, GAYA, THRISSUR = 1028, 1034, 327
FY, Q1 = "MonthUpToMarch", "MonthUpToJune"


def _row(uid, state, district, year, period, **values):
    return {"unique_id": uid, "state_name_hmis": state, "district_name_hmis": district,
            "report_year_hmis": year, "period_hmis": period, "year": year, **values}


def merged_frame() -> pd.DataFrame:
    """Census once per district (repeated on each HMIS row), HMIS for two periods."""
    census = {PATNA: (100.0, 60.0, 10.0), GAYA: (50.0, 20.0, 10.0), THRISSUR: (40.0, 36.0, 4.0)}
    rows = []
    for uid, state, name, del_fy, del_prev, opd in (
            (PATNA, "Bihar", "Patna", 90.0, 85.0, 200.0),
            (GAYA, "Bihar", "Gaya", 70.0, 72.0, None),     # Gaya reported no OPD
            (THRISSUR, "Kerala", "Thrissur", 99.0, 98.0, 80.0)):
        pop, lit, young = census[uid]
        for period, scale in ((FY, 1.0), (Q1, 0.25)):
            rows.append(_row(uid, state, name, "2019-2020", period,
                             total_population_both_sexes_census=pop,
                             literate_population_both_sexes_census=lit,
                             persons_aged_0_to_6_census=young,
                             pct_inst_del_hmis=del_fy * (1 if period == FY else 0.9),
                             pct_inst_del_prev_hmis=del_prev,
                             opd_total_hmis=None if opd is None else opd * scale,
                             opd_total_prev_hmis=None if opd is None else opd * scale * 0.5))
    return pd.DataFrame(rows)


def context(df: pd.DataFrame | None = None, state_df: pd.DataFrame | None = None) -> Context:
    df = fr.prepare(df if df is not None else merged_frame())
    state_df = state_df if state_df is not None else pd.DataFrame()
    return Context(survey_id=1, df=df, state_df=state_df, figures=figs.catalog(df, state_df),
                   slices=fr.slices(df), sources=fr.sources(df), dims=fr.dimensions(df),
                   filled=set(df.columns[df.notna().any()]))


def card(summary, fid):
    return next(c for c in summary["cards"] if c["id"] == fid)


# --- periods ------------------------------------------------------------------

def test_previous_year_and_labels():
    assert fr.previous_year("2019-2020") == "2018-2019"
    assert fr.previous_year("2019-20") == "2018-19"
    assert fr.previous_year("2021") == "2020"
    assert fr.previous_year("latest") is None
    assert fr.period_label(FY) == "Full year (Apr–Mar)"


def test_slices_ordered_and_default_full_year():
    ctx = context()
    assert [s.period for s in ctx.slices] == [Q1, FY]
    assert fr.default_slice(ctx.slices).key == f"2019-2020|{FY}"


# --- cards --------------------------------------------------------------------

def test_census_counted_once_and_literacy_uses_7_plus():
    s = build(context(), None, None, ["KPI-01", "KPI-03"], "KPI-03")
    assert card(s, "KPI-01")["value"] == 190  # not 380: two periods repeat census
    # (60 + 20 + 36) / ((100 - 10) + (50 - 10) + (40 - 4)) * 100
    assert card(s, "KPI-03")["value"] == pytest.approx(116 / 166 * 100, abs=1e-3)
    assert card(s, "KPI-01")["fixed_reference"] and card(s, "KPI-01")["change"] is None


def test_hmis_one_period_and_previous_from_prev_columns():
    s = build(context(), f"2019-2020|{FY}", None, ["KPI-10"], "KPI-10")
    c = card(s, "KPI-10")
    assert c["value"] == pytest.approx((90 + 70 + 99) / 3)
    assert c["previous"] == pytest.approx((85 + 72 + 98) / 3)
    assert c["previous_source"] == "columns" and c["change_kind"] == "pp"
    assert c["verdict"] == "better"
    assert s["previous_label"] == "2018-2019 · Full year (Apr–Mar)"


def test_opd_base_only_counts_reporting_districts():
    s = build(context(), None, None, ["KPI-23"], "KPI-23")
    # Gaya reported no OPD: its population stays out of the base.
    assert card(s, "KPI-23")["value"] == pytest.approx((200 + 80) / (100 + 40) * 1000)


def test_state_scope_districts_india_and_rank():
    s = build(context(), None, "Bihar", ["KPI-10", "KPI-01"], "KPI-10")
    assert s["scope"] == {"type": "state", "name": "Bihar", "sub_level": "district"}
    assert [g["name"] for g in s["groups"]] == ["Patna", "Gaya"]  # best first
    assert card(s, "KPI-10")["value"] == pytest.approx(80.0)
    assert card(s, "KPI-10")["india"] == pytest.approx((90 + 70 + 99) / 3)
    assert s["headline"]["rank"] == {"rank": 2, "of": 2}
    assert s["movers"]["up"][0]["name"] == "Patna" and s["movers"]["down"][0]["name"] == "Gaya"


def test_unknown_place_and_period_refused():
    with pytest.raises(SummaryError):
        build(context(), None, "Atlantis", None, None)
    with pytest.raises(SummaryError):
        build(context(), "1999-2000|X", None, None, None)


def test_trend_uses_previous_year_columns_when_year_not_fetched():
    s = build(context(), None, None, ["KPI-10"], "KPI-10")
    labels = [t["label"] for t in s["trend"]]
    assert labels == ["2018-2019", "2019-2020"]
    assert [p["label"] for p in s["trend"][1]["points"]] == ["Apr–Jun", "Full year (Apr–Mar)"]


def test_heatmap_scores_rank_places_direction_aware():
    df = merged_frame()
    df["infant_deaths_hmis"] = [5.0, 5.0, 1.0, 1.0, 2.0, 2.0]
    df["live_births_hmis"] = [100.0] * 6
    s = build(context(df), None, "Bihar", ["KPI-10", "KPI-21", "KPI-01"], "KPI-10")
    heat = s["heatmap"]
    assert [c["id"] for c in heat["columns"]] == ["KPI-10", "KPI-21", "KPI-01"]
    rows = {r["name"]: r for r in heat["rows"]}
    # Patna: best delivery (1), worse deaths 5% vs 1% (0), larger population (1)
    assert [c["score"] for c in rows["Patna"]["cells"]] == [1.0, 0.0, 1.0]
    assert [c["score"] for c in rows["Gaya"]["cells"]] == [0.0, 1.0, 0.0]
    assert rows["Patna"]["score"] == 67 and heat["rows"][0]["name"] == "Patna"



def test_heatmap_map_outlines_the_states_districts():
    s = build(context(), None, "Bihar", ["KPI-10", "KPI-01"], "KPI-10")
    shape = s["heatmap"]["map"]
    names = {a["name"] for a in shape["areas"]}
    assert shape["level"] == "district" and {"Patna", "Gaya"} <= names
    assert len(names) == 38  # every Bihar district of 2011, with or without data
    assert s["heatmap"]["off_map"] == []
    patna = next(a for a in shape["areas"] if a["name"] == "Patna")
    xs, ys = patna["rings"][0][0::2], patna["rings"][0][1::2]
    assert 0 <= min(xs) and max(xs) <= shape["width"] and 0 <= min(ys) and max(ys) <= shape["height"]
    assert min(xs) <= patna["label"][0] <= max(xs)


def test_india_heatmap_map_is_states_and_unknown_places_are_listed():
    df = merged_frame()
    extra = df[df["unique_id"] == GAYA].copy()
    extra["unique_id"], extra["district_name_hmis"] = None, "Newly Made District"
    s = build(context(pd.concat([df, extra])), None, None, ["KPI-10", "KPI-01"], "KPI-10")
    assert s["heatmap"]["map"]["level"] == "state"
    assert {"Bihar", "Kerala"} <= {a["name"] for a in s["heatmap"]["map"]["areas"]}
    bihar = build(context(pd.concat([df, extra])), None, "Bihar", ["KPI-10", "KPI-01"], "KPI-10")
    assert bihar["heatmap"]["off_map"] == ["Newly Made District"]  # not a 2011 district: no shape


def test_no_map_for_a_place_without_shapes():
    assert geo.outline("Atlantis") is None


# --- insights -----------------------------------------------------------------

def test_insights_range_attention_movers_and_state_vs_india():
    s = build(context(), None, "Bihar", ["KPI-10"], "KPI-10")
    texts = [i["text"] for i in s["insights"]]
    assert any(t.startswith("Institutional Delivery Rate ranges from 70.0% in Gaya to 90.0% in Patna") for t in texts)
    assert any(t.startswith("Gaya needs attention: worst-performing district") and "(lowest at " in t
               for t in texts)
    assert any("largest improvement in Patna (+5.0 pts)" in t and "largest decline in Gaya (-2.0 pts)" in t
               for t in texts)
    assert any("Bihar's Institutional Delivery Rate is 80.0%, below the national" in t for t in texts)
    assert s["insights"][-1]["kind"] == "note"


def test_lower_is_better_reverses_wording():
    df = merged_frame()
    df["infant_deaths_hmis"] = [5.0, 5.0, 1.0, 1.0, 2.0, 2.0]
    df["live_births_hmis"] = [100.0] * 6
    s = build(context(df), None, None, ["KPI-21"], "KPI-21")
    names = [g["name"] for g in s["groups"]]
    assert names[0] == "Kerala"  # fewest deaths first
    # lower is better: the worst place has the highest value (never "highest-performing")
    assert any(i["text"].startswith("Bihar needs attention: worst-performing state") and "(highest at " in i["text"]
               for i in s["insights"])


# --- any merged data: Website figures and live feeds' state figures ---------------

def test_website_only_survey_reports_by_year():
    df = pd.DataFrame([
        {"unique_id": PATNA, "web_state_name": "Bihar", "web_district_name": "Patna", "year": "2023-2024",
         "web_cards_cards_created": 10.0, "web_cards_pct_verified": 50.0},
        {"unique_id": GAYA, "web_state_name": "Bihar", "web_district_name": "Gaya", "year": "2023-2024",
         "web_cards_cards_created": 4.0, "web_cards_pct_verified": 70.0},
        {"unique_id": PATNA, "web_state_name": "Bihar", "web_district_name": "Patna", "year": "2024-2025",
         "web_cards_cards_created": 12.0, "web_cards_pct_verified": 60.0},
        {"unique_id": GAYA, "web_state_name": "Bihar", "web_district_name": "Gaya", "year": "2024-2025",
         "web_cards_cards_created": 6.0, "web_cards_pct_verified": 80.0},
    ])
    ctx = context(df)
    assert [f.id for f in ctx.figures] == ["web_cards_cards_created", "web_cards_pct_verified"]
    count, rate = ctx.by_id["web_cards_cards_created"], ctx.by_id["web_cards_pct_verified"]
    assert (count.kind, rate.kind, rate.unit) == ("count", "rate", "%")
    s = build(ctx, None, "Bihar", None, None)
    assert s["period"]["key"] == "2024-2025"
    assert card(s, "web_cards_cards_created")["value"] == 18  # summed
    assert card(s, "web_cards_pct_verified")["value"] == 70   # averaged, never summed
    assert card(s, "web_cards_cards_created")["change"] == pytest.approx(4 / 14 * 100, abs=1e-3)  # 14 -> 18
    # The indicator dictionary knows "cards created": higher is better, so it improved.
    assert card(s, "web_cards_cards_created")["verdict"] == "better"
    assert len(s["trend"][0]["points"]) == 2


def test_state_only_live_feed_uses_the_sources_own_state_figures():
    state_df = pd.DataFrame([
        {"state_id": 10, "state_name": "Bihar", "year": "2019-2020", "web_pmjay_admissions": 500.0},
        {"state_id": 32, "state_name": "Kerala", "year": "2019-2020", "web_pmjay_admissions": 300.0},
        {"state_id": 10, "state_name": "Bihar", "year": "2018-2019", "web_pmjay_admissions": 400.0},
    ])
    state_df[fr.STATE] = state_df["state_name"].map(fr.canonical_state)
    ctx = context(state_df=state_df)
    figure = ctx.by_id["web_pmjay_admissions"]
    assert figure.state_only and figure.kind == "count"
    india = build(ctx, None, None, ["web_pmjay_admissions"], "web_pmjay_admissions")
    assert card(india, "web_pmjay_admissions")["value"] == 800  # sum of states, a count
    assert {g["name"]: g["value"] for g in india["groups"]}["Kerala"] == 300
    bihar = build(ctx, None, "Bihar", ["web_pmjay_admissions"], "KPI-10")
    c = card(bihar, "web_pmjay_admissions")
    assert c["value"] == 500 and c["previous"] == 400 and c["india"] == 800


def test_no_india_comparison_for_a_one_state_source():
    df = merged_frame()
    df["web_meg_deliveries"] = [None] * 4 + [7.0, 7.0]  # only Kerala's district has it
    s = build(context(df), None, "Kerala", ["web_meg_deliveries", "KPI-10"], "web_meg_deliveries")
    assert card(s, "web_meg_deliveries")["value"] == 7 and card(s, "web_meg_deliveries")["india"] is None
    assert card(s, "KPI-10")["india"] is not None
    assert s["headline"]["rank"] is None
    assert not any("national" in i["text"] for i in s["insights"])


# --- formatting and the PDF ------------------------------------------------------

def test_readable_website_labels():
    assert figs.readable_web_label("Meghalaya deliveries · MEG_MOTHER_DETAILS-pregnancy_id-countdistinct") \
        == "Meghalaya deliveries"
    assert figs.readable_web_label("High risk · TEEN_MOTHERS") == "High risk · Teen mothers"
    assert figs.readable_web_label("ANC · reg_tri_1st") == "ANC · Registrations trimester 1st"
    assert figs.readable_web_label("ANC services · meg_mother_anc_details_source_anc_id_countdistinct") \
        == "ANC services"
    assert figs.readable_web_label("Ayushman Cards Created") == "Ayushman Cards Created"


def test_formatting():
    assert fmt.value(1_162_400_000, "persons", short=True) == "116.24 Cr"
    assert fmt.value(93.84, "%") == "93.8%"
    assert fmt.value(1438.2, "per 1,000") == "1,438"
    assert fmt.change(-0.01, "%", "pp") == "0.0 pts"
    assert fmt.change(6.2, "", "pct") == "+6.2%"


def test_pdf_draws_one_shaded_map_per_indicator():
    s = build(context(), None, "Bihar", ["KPI-10", "KPI-01"], "KPI-10")
    maps = pdf._heat_maps(s, pdf._styles())
    assert [type(f).__name__ for f in maps] == ["Paragraph", "Table", "Paragraph"]
    grid = maps[1]
    assert len(grid._cellvalues) == 1 and all(cell for cell in grid._cellvalues[0])  # two maps side by side
    assert pdf._heat_maps({**s, "heatmap": {k: v for k, v in s["heatmap"].items() if k != "map"}},
                          pdf._styles()) == []


def test_no_map_for_an_indicator_only_one_place_has():
    import copy
    s = copy.deepcopy(build(context(), None, None, ["KPI-10", "KPI-01"], "KPI-10"))
    for row in s["heatmap"]["rows"][1:]:
        row["cells"][1]["value"] = None  # KPI-01 known for one state only
    grid = pdf._heat_maps(s, pdf._styles())[1]
    assert [bool(c) for c in grid._cellvalues[0]] == [True, False]


def test_pdf_renders():
    s = build(context(), None, "Bihar", None, None)
    data = pdf.render(s)
    assert data.startswith(b"%PDF") and len(data) > 5000


# --- endpoints, on a Website-only survey merged for real ---------------------------

def test_endpoints_options_summary_and_report_job(db):
    s = new_survey()
    # Two scraped sites, no Census or HMIS.
    t = web(db, s, [["Patna", "5"], ["Gaya", "3"]])
    other = web(db, s, [["Patna", "7"]], name="Clinics")
    merged(db, s, [], [t, other])
    opts = client.get("/dashboard-report/options", params={"survey_id": s})
    assert opts.status_code == 200, opts.text
    body = opts.json()
    assert COL in body["default_cards"] and body["places"] == ["Bihar"]
    summary = client.post("/dashboard-report/summary", json={"survey_id": s, "place": "Bihar"})
    assert summary.status_code == 200, summary.text
    assert card(summary.json(), COL)["value"] == 8
    assert card(summary.json(), "web_clinics_home_deliveries")["value"] == 7

    resp = client.post("/dashboard-report/reports", json={"survey_id": s, "places": [{"state": "All India"}],
                                                         "all_states": True})
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]
    for _ in range(100):
        status = client.get(f"/dashboard-report/reports/{job_id}").json()
        if status["status"] in ("succeeded", "failed"):
            break
        time.sleep(0.1)
    assert status["status"] == "succeeded", status
    assert [f["place"] for f in status["files"]] == ["All India", "Bihar"]
    pdf_resp = client.get(status["files"][1]["url"])
    assert pdf_resp.status_code == 200 and pdf_resp.content.startswith(b"%PDF")
    assert client.get(f"/dashboard-report/reports/{job_id}/files/../../x.pdf").status_code == 404
    zipped = client.get(status["zip_url"])
    assert zipped.status_code == 200 and zipped.content[:2] == b"PK"


def test_endpoints_refuse_unmerged_survey_and_empty_places():
    s = new_survey()
    assert client.get("/dashboard-report/options", params={"survey_id": s}).status_code == 404
    assert client.post("/dashboard-report/reports", json={"survey_id": s}).status_code == 422
