"""Auto refresh of live feed sources (Task 11)."""
import itertools
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.models import WebClean, WebMaster, WebRaw, WebTable
from app.modules.workflows.etl import adopt, steps, web_refresh
from app.modules.workflows.etl.config import EtlConfig, WebSource, WebTableMapping
from app.modules.workflows.etl.validate import validate_against_db

from .conftest import FakeFetcher, fixture_text, state_of

ABDM = "https://dashboard.abdm.gov.in/abdmservice/api/dashboard/healthstatewise/1.0"
PAGE = "https://dashboard.abdm.gov.in/abdm/"
HITS = json.dumps({"microsite": "A", "type": "HITS", "state_code": "", "district_code": "", "rpttype": ""})
LOCATOR = {"source": "feed", "feed_url": ABDM, "path": "$.list", "pages": 1,
           "request": {"method": "POST", "body": HITS, "headers": {"content-type": "application/json"}}}
_surveys = itertools.count(3200)


def abdm_handler(method, url, body, headers):
    code = state_of(body)
    if code == "17":
        return 500, "{}"
    return 200, fixture_text("abdm_bihar.json" if code == "10" else "abdm_statewise.json")


def feed_table(db, survey):
    template = {"url": ABDM, "method": "POST", "body": HITS,
                "headers": {"content-type": "application/json"}, "path": "$.list",
                "token": None, "replay": "http",
                "state_param": {"where": "body", "key": "state_code",
                                "values": [["10", "Bihar"], ["17", "Meghalaya"]]}}
    t = WebTable(survey_id=survey, name="ABHA", page_url=PAGE, source_locator=LOCATOR,
                 kind="feed", level="state", template=template, place_column="text",
                 indicator_meta={"value": {"name": "ABHA accounts", "kind": "count"}})
    db.add(t); db.commit()
    return t


def source():
    return WebSource(key="web-abdm", label="ABDM", page_url=PAGE, refresh="every_run",
                     tables=[WebTableMapping(locator=LOCATOR, name="ABHA")])


def test_refresh_feed_source_appends_snapshot(db, monkeypatch):
    s = next(_surveys)
    t = feed_table(db, s)
    monkeypatch.setattr(web_refresh, "feed_fetcher", lambda: FakeFetcher(abdm_handler))
    out = web_refresh.refresh_web_source(db, s, source(), lambda m: None)
    assert out.status == "fetched" and out.connector == "web"
    raws = db.query(WebRaw).filter_by(web_table_id=t.id).all()
    assert {r.level for r in raws} == {"state", "district"}
    assert any("1 of 2 states not refreshed" in w for w in out.warnings)
    assert {r.column_name for r in raws} == {"ABHA accounts"}


def test_fallback_to_browser_after_two_http_failures(db, monkeypatch):
    s = next(_surveys)
    t = feed_table(db, s)
    monkeypatch.setattr(web_refresh, "feed_fetcher", lambda: FakeFetcher(lambda *a: (503, "busy")))
    rescans = []

    def fake_rescan(db_, survey_id, src, mappings, progress, outcome, had_success=False):
        rescans.append([m.name for m in mappings])
        return outcome
    monkeypatch.setattr(web_refresh, "_rescan_page", fake_rescan)
    first = web_refresh.refresh_web_source(db, s, source(), lambda m: None)
    assert first.status == "failed" and rescans == []
    db.refresh(t)
    assert t.template["replay"] == "http" and t.template["http_failures"] == 1
    second = web_refresh.refresh_web_source(db, s, source(), lambda m: None)
    db.refresh(t)
    assert t.template["replay"] == "browser" and rescans == [["ABHA"]]
    assert any("browser" in w for w in second.warnings)


def test_two_web_sources_are_a_valid_setup():
    other = WebSource(key="web-nha", label="NHA", page_url="https://dashboard.nha.gov.in/public/",
                      refresh="every_run", tables=[WebTableMapping(locator={"source": "feed"},
                                                                   name="cards")])
    EtlConfig(survey_id=1, sources=[source(), other])  # no error


def test_one_web_source_alone_is_not(db):
    config = EtlConfig(survey_id=1, sources=[source()])
    with pytest.raises(ValueError, match="two sources"):
        validate_against_db(db, config)


def test_adopt_feed_tables_every_run(db):
    s = next(_surveys)
    feed_table(db, s)
    db.add(WebTable(survey_id=s, name="static", page_url=PAGE, source_locator={"source": "html"}))
    db.commit()
    sources = adopt.web_sources(db, s, set())
    by_refresh = {src.refresh: [m.name for m in src.tables] for src in sources}
    assert by_refresh == {"every_run": ["ABHA"], "once": ["static"]}


def test_state_only_setup_merge_step_succeeds(db):
    s = next(_surveys)
    t = feed_table(db, s)
    db.add(WebMaster(survey_id=s, web_table_id=t.id, state_id=10, state_name="Bihar",
                     year="2026-2027", indicator="ABHA accounts", value=5.0, level="state",
                     place_key="s:10", as_of=datetime(2026, 11, 25, tzinfo=timezone.utc)))
    db.add(WebClean(survey_id=s, web_table_id=t.id, state_id=10, state_name="Bihar", matched=True,
                    year="2026-2027", indicator="ABHA accounts", value=5.0, level="state"))
    t.status = "cleaned"
    db.commit()
    ctx = SimpleNamespace(db=db, state={"rebuilt": ["web"]}, progress=lambda m: None,
                          config=SimpleNamespace(survey_id=s, merge=SimpleNamespace(connectors=[], name=None)))
    result = steps.merge(ctx)
    assert result.status == "succeeded", result.error
    assert result.result["state_rows"] == 1


def test_one_state_feed_refreshes_as_that_states_districts(db, monkeypatch):
    from tests.live_feeds.test_detect import MEGHEALTH
    s = next(_surveys)
    template = {"url": "https://analytics.example.in/api/x/data", "method": "POST", "body": "{}",
                "headers": {"content-type": "application/json"}, "path": "$.result[0].data.children",
                "token": None, "replay": "http", "state_param": None, "state_id": 17}
    t = WebTable(survey_id=s, name="Teen mothers", page_url="https://meghealth.example.in/mother",
                 source_locator={"source": "feed", "n": "meg"}, kind="feed", level="district",
                 template=template, place_column="MOTHER_DISTRICT",
                 indicator_meta={"TEEN_MOTHERS": {"name": "Teen mothers", "kind": "count"}})
    db.add(t); db.commit()
    monkeypatch.setattr(web_refresh, "feed_fetcher",
                        lambda: FakeFetcher(lambda *a: (200, json.dumps(MEGHEALTH))))
    src = WebSource(key="web-meg", label="meghealth", page_url=t.page_url, refresh="every_run",
                    tables=[WebTableMapping(locator=t.source_locator, name="Teen mothers")])
    out = web_refresh.refresh_web_source(db, s, src, lambda m: None)
    assert out.status == "fetched", out
    raws = db.query(WebRaw).filter_by(web_table_id=t.id).all()
    assert {r.level for r in raws} == {"district"} and {r.state_text for r in raws} == {"Meghalaya"}
    assert len(raws) == 11 and {r.column_name for r in raws} == {"Teen mothers"}  # all but "NA"
