"""State-level live values in /kpi/aggregate (Task 10)."""
import itertools
from datetime import datetime, timezone

from app.models import WebMaster, WebTable
from app.modules.kpi.service import KpiAggregateRequest, aggregate_for_survey
from app.modules.live_feeds import state_dashboard

_surveys = itertools.count(3100)
AS_OF = datetime(2026, 11, 25, 3, tzinfo=timezone.utc)


def state_feed(db, survey, kind="count"):
    t = WebTable(survey_id=survey, name="NHA cards", page_url="https://dashboard.nha.gov.in/public/",
                 source_locator={"source": "feed", "feed_url": "https://x/cards"}, kind="feed",
                 level="state", status="cleaned",
                 indicator_meta={"value": {"name": "cards", "kind": kind}})
    db.add(t); db.commit()
    for sid, name, value in ((10, "Bihar", 100.0), (18, "Assam", 50.0)):
        db.add(WebMaster(survey_id=survey, web_table_id=t.id, state_id=sid, state_name=name,
                         year="2026-2027", indicator="cards", value=value, level="state",
                         place_key=f"s:{sid}", as_of=AS_OF))
    db.commit()
    state_dashboard.build(db, survey)


def request(survey, group_by):
    return KpiAggregateRequest(
        survey_id=survey, kpis=[{"id": "cards", "aggregation": "sum",
                                 "numerator": "web_nha_cards_cards"}],
        sources=[{"suffix": ""}], group_by=group_by,
        dimensions={"state": {"columns": ["state_id"]}, "district": {"columns": ["unique_id"]}})


def test_state_column_grouped_by_state(db):
    s = next(_surveys)
    state_feed(db, s)
    out = aggregate_for_survey(db, request(s, ["state"]))
    got = out["state_values"]["cards"]
    assert got["overall"]["value"] == 150.0 and got["year"] == "2026-2027"
    assert {g["state_name"]: g["value"] for g in got["groups"]} == {"Bihar": 100.0, "Assam": 50.0}


def test_state_rate_has_no_india_total(db):
    s = next(_surveys)
    state_feed(db, s, kind="rate")
    got = aggregate_for_survey(db, request(s, ["state"]))["state_values"]["cards"]
    assert got["overall"]["value"] is None and "rate" in got["overall"]["note"]
    assert len(got["groups"]) == 2


def test_state_column_unavailable_at_district(db):
    s = next(_surveys)
    state_feed(db, s)
    got = aggregate_for_survey(db, request(s, ["district"]))["state_values"]["cards"]
    assert got["groups"] is None and "state level" in got["note"]
