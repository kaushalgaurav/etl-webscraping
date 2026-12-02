"""Rates built from two Website figures through the indicator dictionary's formulas."""
from datetime import datetime, timezone

import pandas as pd

from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report.summary import Context, build
from app.modules.dashboard_report.webinfo import WebInfo

AS_OF = datetime(2026, 12, 2, tzinfo=timezone.utc)
MAT, DEL = "web_maternal_deaths_maternal_deaths", "web_deliveries_deliveries"
LABELS = {MAT: "Maternal deaths", DEL: "Deliveries"}


def info(table_id, site="dash.example.in", undated=True):
    return WebInfo(table_id=table_id, table_name="t", site=site, figure="x", kind="count",
                   admin_kind=False, undated=undated, as_of=AS_OF)


def frame(maternal, deliveries) -> pd.DataFrame:
    rows = []
    for (uid, name), m, d in zip(((176, "East Khasi Hills"), (175, "Ribhoi"), (171, "West Garo Hills")),
                                 maternal, deliveries):
        rows.append({"unique_id": uid, "web_state_name": "Meghalaya", "web_district_name": name,
                     "year": "2026-2027", MAT: m, DEL: d})
    return fr.prepare(pd.DataFrame(rows))


def by_id(figures, fid):
    return next(f for f in figures if f.id == fid)


RATE_ID = "rate_maternal_deaths_per_1000_deliveries__1"


def test_rate_within_same_site():
    figures = figs.catalog(frame([10, 5, 1], [1000, 500, 100]), web_labels=LABELS,
                           web_info={MAT: info(1), DEL: info(2)})
    r = by_id(figures, RATE_ID)
    assert r.derived and r.kind == "rate" and r.direction == "down"
    assert r.spec == {"id": RATE_ID, "aggregation": "ratio_of_sums", "numerator": MAT,
                      "denominator": DEL, "scale": 1000}
    assert r.label == "Maternal deaths per 1,000 deliveries" and r.unit == "per 1,000 deliveries"
    assert r.columns == [MAT, DEL] and r.table_id == 1
    assert r.period_text == "total up to 02 Dec 2026"
    assert "Maternal deaths" in r.note and "Deliveries" in r.note


def test_no_rate_across_sites():
    figures = figs.catalog(frame([10, 5, 1], [1000, 500, 100]), web_labels=LABELS,
                           web_info={MAT: info(1, site="a.in"), DEL: info(2, site="b.in")})
    assert not [f for f in figures if f.derived]


def test_no_rate_between_dated_and_undated_tables():
    figures = figs.catalog(frame([10, 5, 1], [1000, 500, 100]), web_labels=LABELS,
                           web_info={MAT: info(1), DEL: info(2, undated=False)})
    assert not [f for f in figures if f.derived]


def test_rate_within_one_table_is_allowed_even_across_period_types():
    hi, total = "web_exp_high_risk", "web_exp_pregnancy_id"
    df = frame([1, 1, 1], [1, 1, 1]).rename(columns={MAT: hi, DEL: total})
    figures = figs.catalog(df, web_labels={hi: "Expected Deliveries · High risk expected deliveries",
                                           total: "Expected Deliveries · Pregnancy id"},
                           web_info={hi: info(7), total: info(7)})
    assert by_id(figures, "rate_high_risk_share__7").spec["denominator"] == total


def test_rate_skips_zero_base_and_uses_ratio_of_sums():
    df = frame([10, 5, 1], [1000, 0, 100])
    figures = figs.catalog(df, web_labels=LABELS, web_info={MAT: info(1), DEL: info(2)})
    ctx = Context(survey_id=1, df=df, state_df=pd.DataFrame(), figures=figures, slices=fr.slices(df),
                  sources=fr.sources(df), dims=fr.dimensions(df), filled=set(df.columns[df.notna().any()]))
    s = build(ctx, None, "Meghalaya", [RATE_ID], RATE_ID)
    groups = {g["name"]: g["value"] for g in s["groups"]}
    assert groups["Ribhoi"] is None                      # no deliveries: no rate, never inf or 0
    assert groups["East Khasi Hills"] == 10
    card = next(c for c in s["cards"] if c["id"] == RATE_ID)
    assert card["value"] == round(16 / 1100 * 1000, 4)   # state: ratio of sums (a reported 0 is a value)


def test_state_only_figures_never_pair():
    state_df = pd.DataFrame([{"state_id": 17, "state_name": "Meghalaya", "year": "2026-2027",
                              MAT: 16.0, DEL: 1600.0}])
    state_df[fr.STATE] = state_df["state_name"].map(fr.canonical_state)
    figures = figs.catalog(None, state_df, web_labels=LABELS, web_info={MAT: info(1), DEL: info(2)})
    assert not [f for f in figures if f.derived]


def test_rate_base_is_the_plainest_matching_figure():
    total, t1, t2 = "web_reg_registrations", "web_reg_registrations_trimester_1st", "web_reg_a_registrations_trimester_2nd"
    df = frame([1, 1, 1], [1, 1, 1]).rename(columns={MAT: t1, DEL: total})
    df[t2] = [1.0, 1.0, 1.0]
    figures = figs.catalog(df, web_labels={total: "Registrations", t1: "Registrations trimester 1st",
                                           t2: "Registrations trimester 2nd"},
                           web_info={total: info(5), t1: info(5), t2: info(5)})
    assert by_id(figures, "rate_first_trimester_registration_share__5").spec["denominator"] == total
