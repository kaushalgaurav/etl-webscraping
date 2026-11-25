"""Replaying feeds over HTTP, with token step and drill-down check (Task 3)."""
import json

import pytest

from app.modules.live_feeds import replay
from app.modules.live_feeds.template import FeedTemplate, StateParam, TokenStep

from .conftest import fixture_text, state_of

NHA = "https://apisprod.nha.gov.in/pmjay/prodbis/bisdashboard/bis/"
ABDM = "https://dashboard.abdm.gov.in/abdmservice/api/dashboard/healthstatewise/1.0"
JWT = fixture_text("nha_awsidam.txt").strip()


def nha_template(path="trend", type_="ACGS", records="$.list"):
    return FeedTemplate(url=NHA + path, method="POST",
                        body=json.dumps({"type": type_, "state_code": "", "district_code": "",
                                         "rpttype": ""}),
                        headers={"content-type": "application/json"}, path=records,
                        token=TokenStep(url=NHA + "awsidam", method="POST", where="whole",
                                        prefix="Bearer "))


def nha_handler(expired_once=None):
    state = {"expired": bool(expired_once)}

    def handle(method, url, body, headers):
        if url.endswith("awsidam"):
            return 200, JWT
        if headers.get("authorization") != f"Bearer {JWT}":
            return 500, '{"error":"no token"}'
        if state["expired"]:
            state["expired"] = False
            return 401, "{}"
        code = state_of(body)
        if url.endswith("hospAddmission/trend"):
            return 200, fixture_text("nha_hospadm_bihar.json")
        if url.endswith("hospEmpanell/trend"):
            return 200, fixture_text("nha_hospemp_meghalaya.json")
        if url.endswith("bis/trend"):
            return 200, fixture_text("nha_trend_bihar.json" if code == "10" else "nha_trend_india.json")
        return 404, "{}"
    return handle


def test_fetch_gets_token_then_feed(fake_fetcher):
    f = fake_fetcher(nha_handler())
    payload, token = replay.fetch(nha_template(), f)
    assert token == JWT and len(payload["list"]) == 36
    assert f.calls[0]["url"].endswith("awsidam")
    assert f.calls[1]["headers"]["authorization"] == f"Bearer {JWT}"


def test_fetch_refreshes_token_once_on_401(fake_fetcher):
    f = fake_fetcher(nha_handler(expired_once=True))
    payload, _ = replay.fetch(nha_template(), f)
    assert len(payload["list"]) == 36
    assert sum(c["url"].endswith("awsidam") for c in f.calls) == 2


def test_fetch_puts_state_code_in_body(fake_fetcher):
    f = fake_fetcher(nha_handler())
    payload, _ = replay.fetch(nha_template().model_copy(update={
        "state_param": StateParam(where="body", key="state_code")}), f, state_code="10")
    assert json.loads(f.calls[-1]["body"])["state_code"] == "10"
    assert payload["list"][0]["text"] == "Aurangabad"


def test_fetch_raises_on_error_status(fake_fetcher):
    f = fake_fetcher(lambda *a: (503, "busy"))
    with pytest.raises(replay.ReplayError):
        replay.fetch(FeedTemplate(url=ABDM, method="POST", body="{}", path="$.list"), f)


def test_verify_drill_true_for_district_reply(fake_fetcher):
    param = replay.verify_drill(nha_template(), fake_fetcher(nha_handler()))
    assert param is not None and param.where == "body" and param.key == "state_code"
    assert ("10", "Bihar") in param.values and ("17", "Meghalaya") in param.values
    assert len(param.values) == 35


def test_verify_drill_false_when_code_ignored(fake_fetcher):
    assert replay.verify_drill(nha_template("hospAddmission/trend", "Bstate", "$.hospEmpenalledTrendResp"),
                               fake_fetcher(nha_handler())) is None


def test_verify_drill_false_for_single_row(fake_fetcher):
    assert replay.verify_drill(nha_template("hospEmpanell/trend", "", "$.hospEmpenalledTrendResp"),
                               fake_fetcher(nha_handler())) is None


def test_verify_drill_none_without_state_key(fake_fetcher):
    t = FeedTemplate(url=ABDM, method="POST", body='{"type":"HITS"}', path="$.list")
    assert replay.verify_drill(t, fake_fetcher(nha_handler())) is None


def test_fetch_all_records_failed_states(fake_fetcher):
    def handle(method, url, body, headers):
        code = state_of(body)
        if code == "17":
            return 500, "{}"
        name = "abdm_bihar.json" if code else "abdm_statewise.json"
        return 200, fixture_text(name)
    t = FeedTemplate(url=ABDM, method="POST",
                     body=json.dumps({"microsite": "A", "type": "HITS", "state_code": ""}),
                     path="$.list",
                     state_param=StateParam(where="body", key="state_code",
                                            values=[("10", "Bihar"), ("17", "Meghalaya")]))
    got = replay.fetch_all(t, fake_fetcher(handle))
    assert got.default is not None and set(got.by_state) == {"10"} and got.failed == ["17"]
