"""Feed findings carry a replay template and what detection found (Task 5)."""
import json

from app.models import ScrapeScan
from app.modules.live_feeds import discover
from app.modules.live_feeds.template import RecordedCall, safe_headers
from app.modules.scraping import scan as scan_module
from app.modules.scraping.discover_browser import Feed

from .conftest import fixture_text, state_of

ABDM = "https://dashboard.abdm.gov.in/abdmservice/api/dashboard/healthstatewise/1.0"
NHA = "https://apisprod.nha.gov.in/pmjay/prodbis/bisdashboard/bis/"
JWT = fixture_text("nha_awsidam.txt").strip()
HITS = json.dumps({"microsite": "A", "type": "HITS", "state_code": "", "district_code": "", "rpttype": ""})


def abdm_handler(method, url, body, headers):
    return 200, fixture_text("abdm_bihar.json" if state_of(body) == "10" else "abdm_statewise.json")


def abdm_locator():
    return {"source": "feed", "feed_url": ABDM, "path": "$.list", "pages": 1,
            "request": {"method": "POST", "body": HITS,
                        "headers": {"content-type": "application/json"}}}


def test_describe_state_feed_that_drills(fake_fetcher):
    live = discover.describe(abdm_locator(), json.loads(fixture_text("abdm_statewise.json")),
                             [], fake_fetcher(abdm_handler))
    assert live["level"] == "state" and live["drill"] is True
    assert live["indicators"] == {"value": "count"}
    assert live["template"]["state_param"]["key"] == "state_code"
    assert live["summary"].startswith("healthstatewise HITS")
    assert "district level" in live["summary"]


def test_describe_marks_browser_replay_when_http_fails(fake_fetcher):
    live = discover.describe(abdm_locator(), json.loads(fixture_text("abdm_statewise.json")),
                             [], fake_fetcher(lambda *a: (403, "no")))
    assert live["template"]["replay"] == "browser" and live["drill"] is False


def test_describe_none_for_feed_without_places(fake_fetcher):
    payload = {"list": [{"month": "Jan", "value": "1"}, {"month": "Feb", "value": "2"}]}
    assert discover.describe(abdm_locator(), payload, [], fake_fetcher(abdm_handler)) is None


def test_signals_contain_no_token(fake_fetcher):
    body = json.dumps({"type": "ACGS", "state_code": "", "district_code": "", "rpttype": ""})
    calls = [RecordedCall(NHA + "awsidam", "POST", None, 200, {}, JWT, None),
             RecordedCall(NHA + "trend", "POST", body, 200,
                          safe_headers({"authorization": f"Bearer {JWT}"}), "{}", f"Bearer {JWT}")]
    locator = {"source": "feed", "feed_url": NHA + "trend", "path": "$.list", "pages": 1,
               "request": {"method": "POST", "body": body,
                           "headers": safe_headers({"authorization": f"Bearer {JWT}",
                                                    "content-type": "application/json"})}}

    def handle(method, url, b, headers):
        if url.endswith("awsidam"):
            return 200, JWT
        return 200, fixture_text("nha_trend_bihar.json" if state_of(b) == "10" else "nha_trend_india.json")
    live = discover.describe(locator, json.loads(fixture_text("nha_trend_india.json")), calls,
                             fake_fetcher(handle))
    assert live["drill"] is True and live["template"]["token"]["where"] == "whole"
    assert JWT not in json.dumps(live)


def test_add_feeds_puts_live_signals_on_findings(db, fake_fetcher, tmp_path, monkeypatch):
    monkeypatch.setattr("app.core.config.settings.scrape_dir", tmp_path)
    scan = ScrapeScan(url="https://dashboard.abdm.gov.in/abdm/", options={}, status="running")
    db.add(scan); db.commit()
    run = scan_module._Run(db, scan, fake_fetcher(abdm_handler), lambda m: None)
    feed = Feed(url=ABDM, method="POST", payload=json.loads(fixture_text("abdm_statewise.json")),
                size=3000, request_body=HITS,
                request_headers={"content-type": "application/json"})
    run.add_feeds([feed], calls=[])
    live = run.tables[0].signals["live"]
    assert live["level"] == "state" and live["drill"] is True


def test_add_feeds_names_figures_from_the_page(db, fake_fetcher, tmp_path, monkeypatch):
    """The state figures add up to the card's "Overall", so the figure and the
    table take the card's title; the assistant is not asked (nothing left open)."""
    from app.llm import client as llm_client
    from app.llm.client import FakeLlm
    monkeypatch.setattr("app.core.config.settings.scrape_dir", tmp_path)
    payload = json.loads(fixture_text("abdm_statewise.json"))
    total = sum(float(r["value"]) for r in payload["list"])
    shown = f"{int(total):,}"
    html = (f"<div><span>Ayushman Bharat Health Accounts (ABHA)</span>"
            f"<div>Overall <b>{shown}</b></div></div>")
    scan = ScrapeScan(url="https://dashboard.abdm.gov.in/abdm/", options={}, status="running")
    db.add(scan); db.commit()
    run = scan_module._Run(db, scan, fake_fetcher(abdm_handler), lambda m: None)
    feed = Feed(url=ABDM, method="POST", payload=payload, size=3000, request_body=HITS,
                request_headers={"content-type": "application/json"})
    llm_client.set_client(FakeLlm([]))  # would fail the test if called
    try:
        run.add_feeds([feed], calls=[], html=html)
    finally:
        llm_client.set_client(None)
    live = run.tables[0].signals["live"]
    assert live["labels"]["value"]["name"] == "Ayushman Bharat Health Accounts (ABHA)"
    assert live["suggested_name"] == "Ayushman Bharat Health Accounts (ABHA)"
