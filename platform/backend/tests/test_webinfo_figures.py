"""Website figure details: dictionary-driven kind/direction, clean names, period wording."""
from datetime import datetime, timezone

import pandas as pd

from app.models import WebMaster, WebTable
from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import webinfo
from app.modules.dashboard_report.webinfo import WebInfo
from app.modules.web_warehouse import service as web_service

from tests.web_warehouse.helpers import new_survey

AS_OF = datetime(2026, 12, 2, 6, 0, tzinfo=timezone.utc)


def df_with(*columns) -> pd.DataFrame:
    rows = []
    for uid, district, base in ((1771, "East Khasi Hills", 10.0), (1772, "Ribhoi", 4.0)):
        row = {"unique_id": uid, "web_state_name": "Meghalaya", "web_district_name": district,
               "year": "2026-2027"}
        row.update({c: base + i for i, c in enumerate(columns)})
        rows.append(row)
    return pd.DataFrame(rows)


def info(table_id=1, site="dash.example.in", kind=None, admin_kind=False, undated=True, figure="x"):
    return WebInfo(table_id=table_id, table_name="t", site=site, figure=figure, kind=kind,
                   admin_kind=admin_kind, undated=undated, as_of=AS_OF)


def only(figures):
    assert len(figures) == 1, [f.id for f in figures]
    return figures[0]


def test_dictionary_sets_kind_direction_period():
    col = "web_maternal_deaths_maternal_deaths"
    f = only(figs.catalog(df_with(col), web_labels={col: "Maternal deaths"}, web_info={col: info()}))
    assert (f.kind, f.direction, f.concept, f.period_type) == ("count", "down", "maternal_deaths", "running_total")
    assert f.period_text == "total up to 02 Dec 2026"
    assert f.undated and f.table_id == 1 and f.site == "dash.example.in"
    assert f.public()["period_text"] == "total up to 02 Dec 2026"


def test_dated_table_has_no_period_text():
    col = "web_deliveries_deliveries"
    f = only(figs.catalog(df_with(col), web_labels={col: "Deliveries"}, web_info={col: info(undated=False)}))
    assert f.period_text is None and not f.undated


def test_percentage_stored_as_count_becomes_rate():
    col = "web_abha_pct_abhas_created"
    f = only(figs.catalog(df_with(col), web_labels={col: "% ABHAs Created Vs Est. Population"},
                          web_kinds={col: "count"}, web_info={col: info(kind="count")}))
    assert f.kind == "rate" and f.unit == "%" and f.period_type == "rate"


def test_admin_kind_beats_dictionary():
    col = "web_t_maternal_deaths"
    f = only(figs.catalog(df_with(col), web_labels={col: "Maternal deaths"}, web_kinds={col: "rate"},
                          web_info={col: info(kind="rate", admin_kind=True)}))
    assert f.kind == "rate"


def test_automatic_kind_does_not_beat_dictionary():
    col = "web_t_avg_anc"
    f = only(figs.catalog(df_with(col), web_labels={col: "Average ANC visits"}, web_kinds={col: "count"},
                          web_info={col: info(kind="count")}))
    assert f.kind == "rate"


def test_clean_web_label():
    assert figs.clean_web_label(
        "Registrations · Active Mother Distribution (2) · Registrations trimester 1st") \
        == "Registrations trimester 1st"
    assert figs.clean_web_label("Expected Deliveries · Pregnancy Status wise ANCs · Anaemic") == "Anaemic"
    assert figs.clean_web_label("Deliveries · MEG_MOTHER_PREGNANCY_DETAILS-pregnancy_id-countdistinct") \
        == "Deliveries"
    assert figs.clean_web_label("Expected Deliveries · Pregnancy Status wise ANCs · Pregnancy id") \
        == "Expected Deliveries · Pregnancy Status wise ANCs"
    assert figs.clean_web_label("Deliveries") == "Deliveries"


def test_technical_figure_takes_its_table_concept():
    col = "web_expected_deliveries_pregnancy_status_wise_ancs_pregnancy_id"
    f = only(figs.catalog(df_with(col), web_labels={col: "Expected Deliveries · Pregnancy Status wise ANCs · Pregnancy id"},
                          web_info={col: info()}))
    assert f.concept == "deliveries_expected"


def test_cleaned_labels_stay_unique():
    a, b = "web_a_total", "web_b_total"
    labels = [f.label for f in figs.catalog(df_with(a, b),
                                            web_labels={a: "Deliveries (2) · Total", b: "Registrations · Total"})]
    assert labels == ["Deliveries · Total", "Registrations · Total"]


def test_non_website_figures_unchanged():
    f = only(figs.catalog(pd.DataFrame([{"unique_id": 1, "total_population_census": 5.0}])))
    assert f.concept is None and f.period_text is None and f.group == "Census"


def _feed(db, s, meta):
    t = WebTable(survey_id=s, name="Maternal deaths", page_url="https://www.dash.example.in/mother",
                 source_locator={"source": "feed", "n": s}, kind="feed", level="district",
                 template={"url": "https://dash.example.in/api"}, indicator_meta=meta)
    db.add(t)
    db.commit()
    return t


def test_web_info_reads_tables(db):
    s = new_survey()
    t = _feed(db, s, {"F1": {"name": "Maternal deaths", "kind": "count"}})
    db.add(WebMaster(survey_id=s, web_table_id=t.id, state_name="Meghalaya", state_id=17,
                     district_name="East Khasi Hills", district_id=6, unique_id=176, year="2026-2027",
                     indicator="Maternal deaths", value=3.0, level="district", as_of=AS_OF))
    db.commit()
    got = webinfo.web_info(db, s, ["web_maternal_deaths_maternal_deaths", "other"])
    i = got["web_maternal_deaths_maternal_deaths"]
    assert (i.table_id, i.site, i.figure, i.kind, i.admin_kind, i.undated) == \
        (t.id, "dash.example.in", "Maternal deaths", "count", False, True)
    assert i.as_of.date() == AS_OF.date()
    assert "other" not in got


def test_rename_marks_admin(db):
    s = new_survey()
    t = _feed(db, s, {"F1": {"name": "Maternal deaths", "kind": "count"}})
    web_service.rename_table(db, t.key, indicators={"F1": {"kind": "rate"}})
    db.refresh(t)
    assert t.indicator_meta["F1"]["set_by"] == "admin"
    assert webinfo.web_info(db, s, ["web_maternal_deaths_maternal_deaths"]) == {}  # no master rows yet
