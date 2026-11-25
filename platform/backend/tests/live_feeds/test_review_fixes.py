"""Final-review fixes for live dashboard sources."""
import itertools
import json
from datetime import datetime, timezone
from types import SimpleNamespace

from app.models import WebClean, WebMaster, WebRaw, WebTable
from app.modules.kpi.service import KpiAggregateRequest, aggregate_for_survey
from app.modules.live_feeds import detect, discover, snapshot
from app.modules.live_feeds.replay import FetchAll
from app.modules.live_feeds.template import RecordedCall, learn, safe_headers
from app.modules.merging.run import run_merge
from app.modules.scraping import feeds
from app.modules.web_warehouse import service as web_service
from app.modules.workflows.etl import steps, web_refresh
from app.modules.workflows.etl.config import WebSource, WebTableMapping

from .conftest import FakeFetcher, fixture_text, state_of

_surveys = itertools.count(3400)
AS_OF = datetime(2026, 11, 25, 3, tzinfo=timezone.utc)
ABDM = "https://dashboard.abdm.gov.in/abdmservice/api/dashboard/healthstatewise/1.0"
HITS = json.dumps({"microsite": "A", "type": "HITS", "state_code": "", "district_code": "", "rpttype": ""})


def feed(db, survey, name, rows, template=None):
    t = WebTable(survey_id=survey, name=name, page_url="https://dashboard.abdm.gov.in/abdm/",
                 source_locator={"source": "feed", "feed_url": f"https://x/{name}"}, kind="feed",
                 level="state", status="cleaned", place_column="text", template=template,
                 indicator_meta={"value": {"name": "cards", "kind": "count"}})
    db.add(t); db.commit()
    for level, sid, uid, value in rows:
        common = dict(survey_id=survey, web_table_id=t.id, state_id=sid, unique_id=uid,
                      state_name="Bihar", district_name="Gaya" if uid else None,
                      year="2026-2027", indicator="cards", value=value, level=level)
        db.add(WebMaster(**common, place_key=f"s:{sid}" if level == "state" else f"d:{uid}",
                         as_of=AS_OF))
        db.add(WebClean(**common, matched=True, as_of=AS_OF))
    db.commit()
    return t


# 1. District values of a drill-down feed stay reachable through /kpi/aggregate.
def test_drill_feed_district_values_reach_the_explorer(db):
    s = next(_surveys)
    a = feed(db, s, "ABDM abha", [("district", 10, 1020, 7.0), ("state", 10, None, 70.0)])
    b = feed(db, s, "NHA cards", [("district", 10, 1020, 3.0)])
    run_merge(db, {"survey_id": s, "web_tables": [a.key, b.key], "connectors": []})
    body = KpiAggregateRequest(
        survey_id=s, kpis=[{"id": "abha", "aggregation": "sum", "numerator": "web_abdm_abha_cards"}],
        sources=[{"suffix": ""}], group_by=["district"], time={"year": "2026-2027"},
        dimensions={"district": {"columns": ["unique_id"]}, "state": {"columns": ["web_state_id"]}})
    out = aggregate_for_survey(db, body)
    assert "abha" not in out["state_values"]
    assert out["groups"] and out["groups"][0]["kpis"]["abha"]["value"] == 7.0
    by_state = aggregate_for_survey(db, body.model_copy(update={"group_by": ["state"]}))
    assert by_state["state_values"]["abha"]["groups"][0]["value"] == 70.0  # the source's own


# 2. A state-only survey's run doesn't stop at the KPI step.
def test_compute_metrics_skips_without_district_rows(db):
    s = next(_surveys)
    ctx = SimpleNamespace(db=db, config=SimpleNamespace(survey_id=s, kpis=None), run=None,
                          progress=lambda m: None)
    result = steps.compute_metrics(ctx)
    assert result.status == "skipped" and "state" in result.result["reason"]


# 3. No header values beyond the safe list are stored; a token in an x-* header is a token step.
def test_x_headers_are_not_stored():
    assert safe_headers({"X-Api-Key": "secret", "X-Request-Id": "r1",
                         "Content-Type": "application/json"}) == {"content-type": "application/json"}


def test_token_in_x_header_is_learned():
    jwt = fixture_text("nha_awsidam.txt").strip()
    url = "https://api.example.gov.in/data"
    calls = [RecordedCall("https://api.example.gov.in/token", "POST", None, 200, {}, jwt, None),
             RecordedCall(url, "POST", "{}", 200, {"content-type": "application/json"}, "{}", None,
                          secrets={"x-auth-token": jwt})]
    locator = {"source": "feed", "feed_url": url, "path": "$.list",
               "request": {"method": "POST", "body": "{}", "headers": {"content-type": "application/json"}}}
    t = learn(locator, calls)
    assert t.token is not None and t.token.header == "x-auth-token" and t.token.prefix == ""
    assert jwt not in t.model_dump_json()


# 4. Volatile request details don't change a feed's identity.
def test_locator_ignores_headers_and_volatile_body_keys():
    base = {"source": "feed", "feed_url": "https://x/api?a=1&_=1700000000", "path": "$.list",
            "pages": 1, "request": {"method": "POST", "body": json.dumps({"type": "HITS", "ts": 1}),
                                    "headers": {"x-request-id": "a"}}}
    again = {**base, "feed_url": "https://x/api?a=1&_=1800000000",
             "request": {"method": "POST", "body": json.dumps({"type": "HITS", "ts": 2}),
                         "headers": {"x-request-id": "b"}}}
    other = {**base, "request": {"method": "POST", "body": json.dumps({"type": "HFTS", "ts": 1}),
                                 "headers": {}}}
    assert feeds.locator_matches(base, again)
    assert not feeds.locator_matches(base, other)


# 5. A verified drill-down keeps a state's matched districts even when many are post-2011.
def test_state_with_many_new_districts_keeps_matched_ones(db):
    s = next(_surveys)
    t = WebTable(survey_id=s, name="ABHA", page_url="https://x", source_locator={}, kind="feed",
                 template={"path": "$.list"}, indicator_meta={"value": {"name": "ABHA", "kind": "count"}})
    db.add(t); db.commit()
    reply = {"list": [{"text": "Gaya", "value": "1"}, {"text": "Patna", "value": "2"},
                      {"text": "New District A", "value": "3"}, {"text": "New District B", "value": "4"},
                      {"text": "New District C", "value": "5"}]}
    result = snapshot.write(db, t, FetchAll(by_state={"10": reply}), AS_OF)
    assert result.states_ok == ["10"] and result.states_failed == []
    assert result.rows == 2 and {"New District A", "New District B", "New District C"} <= set(result.dropped)


# 6. After the browser fallback, district figures that can't refresh are reported.
def test_browser_fallback_reports_frozen_district_values(db, monkeypatch):
    s = next(_surveys)
    template = {"url": ABDM, "method": "POST", "body": HITS, "headers": {}, "path": "$.list",
                "token": None, "replay": "browser",
                "state_param": {"where": "body", "key": "state_code", "values": [["10", "Bihar"]]}}
    locator = {"source": "feed", "feed_url": ABDM, "path": "$.list"}
    t = WebTable(survey_id=s, name="ABHA", page_url="https://dashboard.abdm.gov.in/abdm/",
                 source_locator=locator, kind="feed", template=template)
    db.add(t); db.commit()
    monkeypatch.setattr(web_refresh, "_rescan_page",
                        lambda db_, sid, src, mappings, progress, outcome, had_success=False: outcome)
    src = WebSource(key="w", label="ABDM", page_url=t.page_url, refresh="every_run",
                    tables=[WebTableMapping(locator=locator, name="ABHA")])
    out = web_refresh.refresh_web_source(db, s, src, lambda m: None)
    assert out.status == "needs_review"
    assert any("district" in w for w in out.warnings)


# 7. Cleaning a feed table only processes the new snapshot.
def test_feed_clean_is_incremental(db):
    s = next(_surveys)
    t = WebTable(survey_id=s, name="ABHA", page_url="https://x", source_locator={}, kind="feed",
                 indicator_meta={"value": {"name": "ABHA", "kind": "count"}})
    db.add(t); db.commit()

    def add(n, as_of):
        db.add(WebRaw(survey_id=s, web_table_id=t.id, row_number=n, place_text="Bihar",
                      state_text="Bihar", year_text="2026-2027", column_name="ABHA",
                      value_text=str(n), level="state", as_of=as_of))
        db.commit()
    add(1, AS_OF)
    web_service.build_clean(db, survey_id=s)
    first = db.query(WebClean).filter_by(web_table_id=t.id).one()
    first.indicator = "already cleaned"  # a full rebuild would rewrite this row
    db.commit()
    add(2, datetime(2026, 11, 26, 3, tzinfo=timezone.utc))
    web_service.build_clean(db, survey_id=s)
    rows = db.query(WebClean).filter_by(web_table_id=t.id).order_by(WebClean.as_of).all()
    assert len(rows) == 2 and rows[0].indicator == "already cleaned"
    rows[0].indicator = "ABHA"
    db.commit()
    web_service.build_master(db, survey_id=s)
    assert db.query(WebMaster).filter_by(web_table_id=t.id).one().value == 2.0


# 8. One failing website source doesn't stop the healthy ones being rebuilt.
def test_rebuild_web_when_one_web_source_failed(db):
    s = next(_surveys)
    feed(db, s, "ABDM abha", [("state", 10, None, 70.0)])
    ctx = SimpleNamespace(db=db, progress=lambda m: None, config=SimpleNamespace(survey_id=s),
                          state={"sources": [{"key": "abdm", "status": "fetched", "connector": "web"},
                                             {"key": "nha", "status": "failed", "connector": "web"}]})
    result = steps.rebuild_layers(ctx)
    assert "web" in result.result["rebuilt"], (result.warnings, result.error)


# UX: a few real values per figure so a person can match it to the page's chart.
def test_describe_includes_sample_values():
    payload = json.loads(fixture_text("abdm_statewise.json"))
    locator = {"source": "feed", "feed_url": ABDM, "path": "$.list", "pages": 1,
               "request": {"method": "POST", "body": HITS, "headers": {"content-type": "application/json"}}}
    handler = lambda m, u, b, h: (200, fixture_text("abdm_bihar.json" if state_of(b) == "10"
                                                    else "abdm_statewise.json"))
    live = discover.describe(locator, payload, [], FakeFetcher(handler))
    sample = live["sample"]
    assert 1 <= len(sample) <= 3 and sample[0]["place"] and sample[0]["values"]["value"] > 0
