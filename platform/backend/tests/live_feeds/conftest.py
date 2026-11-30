import json
from pathlib import Path

import pytest

from app.modules.scraping.fetcher import Fetched

FIX = Path(__file__).parent / "fixtures"


def fixture_text(name: str) -> str:
    return (FIX / name).read_text()


class FakeFetcher:
    """Answers `send` from a handler(method, url, body, headers) -> (status, text)."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def send(self, method, url, *, body, headers, max_bytes):
        self.calls.append({"method": method, "url": url, "body": body, "headers": dict(headers)})
        status, text = self.handler(method, url, body, headers)
        return Fetched(url=url, final_url=url, status=status, content_type="application/json",
                       content=text.encode(), filename="feed")


@pytest.fixture
def fake_fetcher():
    return FakeFetcher


def state_of(body):
    try:
        return json.loads(body or "{}").get("state_code", "")
    except ValueError:
        return ""
