"""Insight rules: rates rank places, counts get shares, never count-vs-national."""
from datetime import datetime, timezone

import pandas as pd

from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.summary import Context, build
from app.modules.dashboard_report.webinfo import WebInfo

from tests.test_dashboard_report import context as named_context

AS_OF = datetime(2026, 12, 2, tzinfo=timezone.utc)
MAT, DEL = "web_maternal_deaths_maternal_deaths", "web_deliveries_deliveries"
LABELS = {MAT: "Maternal deaths", DEL: "Deliveries"}
RATE = "rate_maternal_deaths_per_1000_deliveries__1"
DISTRICTS = [(176, "East Khasi Hills", 30, 9000), (174, "West Khasi Hills", 20, 2000),
             (171, "West Garo Hills", 10, 4000), (175, "Ribhoi", 5, 1000), (172, "East Garo Hills", 2, 1000),
             (173, "South Garo Hills", 1, 1000)]


def info(table_id):
    return WebInfo(table_id=table_id, table_name="t", site="dash.example.in", figure="x", kind="count",
                   admin_kind=False, undated=True, as_of=AS_OF)


def ctx(unmatched=None) -> Context:
    df = fr.prepare(pd.DataFrame([
        {"unique_id": u, "web_state_name": "Meghalaya", "web_district_name": n, "year": "2026-2027",
         MAT: float(m), DEL: float(d)} for u, n, m, d in DISTRICTS]))
    figures = figs.catalog(df, web_labels=LABELS, web_info={MAT: info(1), DEL: info(2)})
    return Context(survey_id=1, df=df, state_df=pd.DataFrame(), figures=figures, slices=fr.slices(df),
                   sources=fr.sources(df), dims=fr.dimensions(df), filled=set(df.columns[df.notna().any()]),
                   unmatched=unmatched or [])


def texts(summary):
    return [i["text"] for i in summary["insights"]]


def test_headline_prefers_derived_rate():
    c = ctx()
    assert figs.default_headline(c.figures, figs.default_cards(c.figures)) == RATE
    assert figs.default_cards(c.figures)[0] == RATE


def test_no_needs_attention_or_national_comparison_for_counts():
    s = build(ctx(), None, "Meghalaya", [MAT], MAT)
    assert not any("needs attention" in t or "national" in t for t in texts(s))


def test_share_and_concentration_for_counts():
    s = build(ctx(), None, "Meghalaya", [DEL], DEL)
    t = texts(s)
    assert any(x.startswith("East Khasi Hills holds 50% of Meghalaya's Deliveries (9,000 of 18,000)") for x in t)
    assert any(x.startswith("1 of 6 districts hold 50% of Deliveries: East Khasi Hills") for x in t)


def test_rates_rank_places_and_show_the_gap():
    s = build(ctx(), None, "Meghalaya", [RATE], RATE)
    t = texts(s)
    # worst by rate is West Khasi Hills (10 per 1,000), not the biggest district
    assert any(x.startswith("West Khasi Hills needs attention") for x in t)
    assert any(x.startswith("West Khasi Hills is at 10") and "worse than Meghalaya's" in x for x in t)


def test_period_text_in_range_sentence():
    s = build(ctx(), None, "Meghalaya", [DEL], DEL)
    assert any(x.startswith("Deliveries ranges from") and x.endswith("(total up to 02 Dec 2026).") for x in texts(s))


def test_unrecognised_places_sentence():
    s = build(ctx(["North Garo Hills", "Gotham"]), None, "Meghalaya", [DEL], DEL)
    assert ("2 places in the source are not in the district list and are left out: "
            "Gotham, North Garo Hills.") in texts(s)   # sorted


def test_named_kpi_surveys_unchanged():
    c = named_context()
    assert not [f for f in c.figures if f.derived]
    assert figs.default_headline(c.figures, figs.default_cards(c.figures)) == "KPI-10"
    s = build(c, None, "Bihar", None, None)
    assert any("national" in x for x in texts(s))          # KPI-10 is a rate: still compared


def test_named_kpi_survey_insights_pinned():
    """Census + HMIS surveys get the same stronger rules (spec Goal 5): rates rank
    places and show the gap from the state. Pinned so any later change is seen."""
    assert texts(build(named_context(), None, "Bihar", None, None)) == [
        "Institutional Delivery Rate ranges from 70.0% in Gaya to 90.0% in Patna across 2 districts.",
        "Gaya needs attention: worst-performing district on Institutional Delivery Rate (lowest at 70.0%; "
        "best is Patna at 90.0%).",
        "Gaya is at 70.0%, worse than Bihar's 80.0% (a gap of 10.0%).",
        "Versus 2018-2019 · Full year (Apr–Mar): largest improvement in Patna (+5.0 pts), largest decline in "
        "Gaya (-2.0 pts).",
        "Bihar's Institutional Delivery Rate is 80.0%, below the national 86.3%; ranks 2 of 2 states.",
        "Institutional Delivery Rate improved: +1.5 pts versus 2018-2019 · Full year (Apr–Mar).",
        "OPD Utilization improved: +100.0% versus 2018-2019 · Full year (Apr–Mar).",
        "OPD(Ayush+Allopathic) rose: +100.0% versus 2018-2019 · Full year (Apr–Mar).",
        "Institutional Delivery Rate: average of the district values (not population-weighted). Values above "
        "100% mean reporting against an estimated base, not coverage.",
    ]
