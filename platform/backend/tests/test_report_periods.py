"""Honest periods for figures whose source gives none, and unrecognised places."""
from datetime import datetime, timezone

import pandas as pd

from app.models import WebTable
from app.modules.dashboard_report import figures as figs
from app.modules.dashboard_report import frame as fr
from app.modules.dashboard_report import service
from app.modules.dashboard_report.summary import Context, build
from app.modules.dashboard_report.webinfo import WebInfo
from app.modules.web_warehouse import unmatched

from tests.web_warehouse.helpers import new_survey

AS_OF = datetime(2026, 12, 2, tzinfo=timezone.utc)
DEL = "web_deliveries_deliveries"


def info(undated=True):
    return WebInfo(table_id=1, table_name="Deliveries", site="dash.example.in", figure="Deliveries",
                   kind="count", admin_kind=False, undated=undated, as_of=AS_OF)


def two_years() -> pd.DataFrame:
    rows = []
    for year, scale in (("2025-2026", 1.0), ("2026-2027", 1.5)):
        for uid, name, v in ((176, "East Khasi Hills", 100.0), (175, "Ribhoi", 40.0)):
            rows.append({"unique_id": uid, "web_state_name": "Meghalaya", "web_district_name": name,
                         "year": year, DEL: v * scale})
    return fr.prepare(pd.DataFrame(rows))


def context(undated: bool) -> Context:
    df = two_years()
    figures = figs.catalog(df, web_labels={DEL: "Deliveries"}, web_info={DEL: info(undated)})
    slices = service.relabel_undated(fr.slices(df), figures, has_main=fr.has_hmis(df))
    return Context(survey_id=1, df=df, state_df=pd.DataFrame(), figures=figures, slices=slices,
                   sources=fr.sources(df), dims=fr.dimensions(df), filled=set(df.columns[df.notna().any()]),
                   unmatched=["North Garo Hills"])


def test_undated_running_total_label_and_no_change():
    ctx = context(undated=True)
    assert [s.label for s in ctx.slices] == ["Published during 2025-2026", "Latest published (02 Dec 2026)"]
    assert [s.key for s in ctx.slices] == ["2025-2026", "2026-2027"]      # keys unchanged
    s = build(ctx, None, "Meghalaya", [DEL], DEL)
    card = s["cards"][0]
    assert card["value"] == 210 and card["previous"] is None and card["change"] is None
    assert card["period_text"] == "total up to 02 Dec 2026"
    assert s["movers"] == {"up": [], "down": []}
    assert all(p["value"] is None for line in s["trend"] for p in line["points"]) or s["trend"] == []
    assert "total up to 02 Dec 2026" in s["headline"]["definition"]
    assert s["meta"]["unmatched"] == ["North Garo Hills"]


def test_dated_tables_keep_year_labels_and_change():
    ctx = context(undated=False)
    assert [s.label for s in ctx.slices] == ["2025-2026", "2026-2027"]
    card = build(ctx, None, "Meghalaya", [DEL], DEL)["cards"][0]
    assert card["previous"] == 140 and card["change"] is not None


def test_relabel_leaves_hmis_surveys_alone():
    slices = [fr.Slice("2019-2020|MonthUpToMarch", "2019-2020 · Full year", "2019-2020", "MonthUpToMarch", {})]
    figures = figs.catalog(two_years(), web_labels={DEL: "Deliveries"}, web_info={DEL: info()})
    assert service.relabel_undated(slices, figures, has_main=True) == slices


def _table(db, s, summary, name):
    t = WebTable(survey_id=s, name=name, page_url="https://dash.example.in/x",
                 source_locator={"source": "feed", "n": name}, kind="feed", level="district",
                 template={}, match_summary=summary)
    db.add(t)
    db.commit()
    return t


def test_unmatched_places_from_clean_and_feed_reads(db):
    s = new_survey()
    _table(db, s, {"unmatched": ["Atlantis Hills", "Total"], "dropped": ["NA", "", "Atlantis Hills"]}, "A")
    t = _table(db, s, None, "B")
    unmatched.remember_dropped(t, ["Gotham", "_Meghalaya", "N/A"])
    db.commit()
    assert unmatched.unmatched_places(db, s) == [{"name": "Atlantis Hills", "state": None},
                                                 {"name": "Gotham", "state": None}]


def test_clean_keeps_names_dropped_at_read(db):
    from app.modules.web_warehouse import service as web_service
    from tests.web_warehouse.helpers import saved_table
    s = new_survey()
    t = saved_table(db, s, ["District", "Home deliveries"], [["Patna", "5"]], name="Deliveries", year="2019-2020")
    unmatched.remember_dropped(t, ["Gotham"])
    db.commit()
    web_service.build_clean(db, survey_id=s, table=t.key)
    db.refresh(t)
    assert t.match_summary["dropped"] == ["Gotham"]
