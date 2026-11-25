"""Fetcher.send: replaying a data feed (any method, body, headers) through the same guard."""
import json

import pytest

from app.modules.scraping import safety
from app.modules.scraping.fetcher import Fetcher


def test_send_posts_body_and_headers(httpserver, loopback_ok):
    httpserver.expect_request("/feed", method="POST", data='{"state_code":"10"}',
                              headers={"X-Probe": "yes", "Content-Type": "application/json"}
                              ).respond_with_json({"list": [{"text": "Patna", "value": "1"}]})
    got = Fetcher(policy=loopback_ok).send(
        "POST", httpserver.url_for("/feed"), body='{"state_code":"10"}',
        headers={"Content-Type": "application/json", "X-Probe": "yes"}, max_bytes=10_000)
    assert got.status == 200
    assert json.loads(got.content)["list"][0]["text"] == "Patna"


def test_send_get_with_no_body(httpserver, loopback_ok):
    httpserver.expect_request("/g", method="GET").respond_with_data("ok")
    got = Fetcher(policy=loopback_ok).send("GET", httpserver.url_for("/g"), body=None,
                                           headers={}, max_bytes=100)
    assert got.content == b"ok"


def test_send_refuses_private_address(httpserver):
    with pytest.raises(safety.ScrapeBlocked) as e:
        Fetcher().send("POST", httpserver.url_for("/feed"), body="{}", headers={}, max_bytes=100)
    assert e.value.code == "private_address"


def test_send_caps_size(httpserver, loopback_ok):
    httpserver.expect_request("/big", method="POST").respond_with_data("x" * 5000)
    with pytest.raises(safety.ScrapeBlocked) as e:
        Fetcher(policy=loopback_ok).send("POST", httpserver.url_for("/big"), body="",
                                         headers={}, max_bytes=100)
    assert e.value.code == "too_large"


def test_send_returns_error_status_without_raising(httpserver, loopback_ok):
    httpserver.expect_request("/e", method="POST").respond_with_data("no", status=500)
    got = Fetcher(policy=loopback_ok).send("POST", httpserver.url_for("/e"), body="",
                                           headers={}, max_bytes=100)
    assert got.status == 500
