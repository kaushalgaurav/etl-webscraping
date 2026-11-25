"""Recording feed requests and learning a replayable template (Task 2)."""
import json
from pathlib import Path

import pandas as pd

from app.modules.live_feeds.template import RecordedCall, learn, safe_headers, state_key
from app.modules.scraping import feeds
from app.modules.scraping.discover_browser import Feed

FIX = Path(__file__).parent / "fixtures"
NHA = "https://apisprod.nha.gov.in/pmjay/prodbis/bisdashboard/bis/"
ABDM = "https://dashboard.abdm.gov.in/abdmservice/api/dashboard/healthstatewise/1.0"
JWT = (FIX / "nha_awsidam.txt").read_text().strip()


def body(t, code=""):
    return json.dumps({"type": t, "state_code": code, "district_code": "", "rpttype": ""})


def feed(url, req_body, payload, auth=None):
    headers = {"content-type": "application/json"}
    if auth:
        headers["authorization"] = auth
    return Feed(url=url, method="POST", payload=payload, size=10, request_body=req_body,
                request_headers=safe_headers(headers))


def test_locator_keeps_request_and_distinguishes_bodies():
    payload = json.loads((FIX / "abdm_statewise.json").read_text())
    a = feeds.collect(feed(ABDM, body("HITS"), payload), None, max_pages=1, max_bytes=10**6,
                      byte_budget=10**7)
    b = feeds.collect(feed(ABDM, body("HFR"), payload), None, max_pages=1, max_bytes=10**6,
                      byte_budget=10**7)
    la, lb = a.tables[0].locator, b.tables[0].locator
    assert la["request"]["method"] == "POST" and la["request"]["body"] == body("HITS")
    assert la["feed_url"] == lb["feed_url"] and la != lb


def test_safe_headers_masks_token_and_drops_cookies():
    got = safe_headers({"Content-Type": "application/json", "Cookie": "s=1",
                        "Authorization": f"Bearer {JWT}", "X-Api-Key": "k",
                        "X-Amz-Cf-Id": "z", "User-Agent": "u", "Origin": "https://a.gov.in"})
    assert got == {"content-type": "application/json", "authorization": "Bearer <token>",
                   "x-api-key": "k", "origin": "https://a.gov.in"}


def _nha_calls():
    return [
        RecordedCall(url=NHA + "awsidam", method="POST", body=None, status=200,
                     headers={"content-type": "application/json"}, text_head=JWT, real_auth=None),
        RecordedCall(url=NHA + "trend", method="POST", body=body("ACGS"), status=500,
                     headers=safe_headers({"authorization": "Bearer null"}), text_head="{}",
                     real_auth="Bearer null"),
        RecordedCall(url=NHA + "trend", method="POST", body=body("ACGS"), status=200,
                     headers=safe_headers({"authorization": f"Bearer {JWT}",
                                           "content-type": "application/json"}),
                     text_head="{}", real_auth=f"Bearer {JWT}"),
    ]


def _locator(url, req_body, auth=True):
    headers = {"content-type": "application/json"}
    if auth:
        headers["authorization"] = "Bearer <token>"
    return {"source": "feed", "feed_url": url, "path": "$.list", "pages": 1,
            "request": {"method": "POST", "body": req_body, "headers": headers}}


def test_token_found_as_whole_reply():
    t = learn(_locator(NHA + "trend", body("ACGS")), _nha_calls())
    assert t.token is not None and t.token.where == "whole"
    assert t.token.url == NHA + "awsidam" and t.token.header == "authorization"
    assert t.token.prefix == "Bearer " and t.replay == "http"


def test_token_found_in_json_path():
    calls = _nha_calls()
    calls[0] = RecordedCall(url=NHA + "login", method="POST", body="{}", status=200,
                            headers={}, text_head=json.dumps({"data": {"token": JWT}}),
                            real_auth=None)
    t = learn(_locator(NHA + "trend", body("ACGS")), calls)
    assert t.token.where == "$.data.token" and t.token.url == NHA + "login"


def test_token_without_a_source_means_browser_replay():
    calls = _nha_calls()[1:]
    t = learn(_locator(NHA + "trend", body("ACGS")), calls)
    assert t.token is None and t.replay == "browser"


def test_no_token_when_feed_has_no_auth():
    calls = [RecordedCall(url=ABDM, method="POST", body=body("HITS"), status=200,
                          headers={"content-type": "application/json"}, text_head="{}",
                          real_auth=None)]
    t = learn(_locator(ABDM, body("HITS"), auth=False), calls)
    assert t.token is None and t.replay == "http" and t.method == "POST"
    assert t.body == body("HITS") and t.path == "$.list"


def test_state_key_from_body_and_query():
    assert state_key(body("ACGS"), NHA + "trend") == ("body", "state_code")
    assert state_key(None, "https://x.gov.in/api?StateId=&year=2024") == ("query", "StateId")
    assert state_key('{"type":"x"}', "https://x.gov.in/api") is None


def test_template_never_contains_token_value():
    t = learn(_locator(NHA + "trend", body("ACGS")), _nha_calls())
    assert JWT not in t.model_dump_json()
