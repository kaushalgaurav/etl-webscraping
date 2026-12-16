"""Shared test setup.

The environment is set before any `app` import: settings are read once at
import time, so a throwaway SQLite file and staging folder must already be in
place, or the tests would touch the real database and data/ folder.
"""
import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="platform-tests-"))
os.environ["PLATFORM_DATABASE_URL"] = f"sqlite:///{(_TMP / 'test.db').as_posix()}"
os.environ["PLATFORM_SCRAPE_DIR"] = str(_TMP / "staging")
os.environ["PLATFORM_UPLOAD_STAGING_DIR"] = str(_TMP / "upload_staging")
os.environ["PLATFORM_UPLOADS_LOCAL_DIR"] = str(_TMP / "uploads")
os.environ["PLATFORM_SCRAPE_HOST_INTERVAL_SECONDS"] = "0"
# Browser tests opt in (the `browser_ok` fixture); the rest stay plain HTTP.
os.environ["PLATFORM_SCRAPE_BROWSER_ENABLED"] = "false"
# Tests drive the scheduler by calling tick() themselves.
os.environ["PLATFORM_WORKFLOW_SCHEDULER_ENABLED"] = "false"
os.environ["PLATFORM_AGENT_INDEX_ON_STARTUP"] = "false"  # tests index what they need
os.environ["PLATFORM_AGENT_DATA_TOOLS"] = "lookups"  # query-mode tests switch it on themselves
os.environ["PLATFORM_AGENT_REVIEW_ANSWERS"] = "false"  # scripted replies; review tests switch it on
os.environ["PLATFORM_SCRAPE_SUGGEST_CHOICES"] = "false"  # tests switch it on themselves
os.environ["PLATFORM_FORECAST_ENABLED"] = "false"  # forecast tests switch it on / use a fake backend
os.environ["PLATFORM_REPORTS_DIR"] = str(_TMP / "reports")
# No login check by default (the server's default is enforce); tests/auth switch it on themselves.
os.environ["PLATFORM_AUTH_MODE"] = "off"
# No test may reach the real model (.env holds a real key): an empty key makes
# every real client call fail fast as "unavailable". Tests use FakeLlm.
os.environ["PLATFORM_LLM_API_KEY"] = ""
os.environ["AWS_BEARER_TOKEN_BEDROCK"] = ""
# No test may reach Sarvam or Google Translate (tests inject a fake with translation.set_client).
os.environ["SARVAM_API_KEY"] = ""
os.environ["GOOGLE_TRANSLATE_API_KEY"] = ""
# No test may reach real S3 (.env may hold the portal's bucket and keys).
os.environ["AWS_BUCKET"] = ""
os.environ["AWS_ACCESS_KEY_ID"] = "testing"
os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"

import pytest  # noqa: E402

import app.models  # noqa: E402,F401  (registers every table)
from app.db.base import Base  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from sqlalchemy import event  # noqa: E402


@event.listens_for(engine, "connect")
def _enforce_foreign_keys(dbapi_connection, _record):
    """Postgres enforces foreign keys and production runs on it; SQLite only
    does when asked, and a test that can't see a broken FK proves nothing."""
    dbapi_connection.execute("PRAGMA foreign_keys=ON")


Base.metadata.create_all(engine)


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def loopback_ok():
    """Address policy that also allows loopback, for the local test server."""
    from app.modules.scraping import safety

    return lambda ip: ip.is_loopback or safety.is_public_address(ip)


@pytest.fixture(scope="session")
def _chromium_problem():
    """None when Playwright's Chromium launches here, else why not."""
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # not installed, browser not downloaded, ...
        return str(exc).splitlines()[0]
    return None


@pytest.fixture
def browser_ok(_chromium_problem, monkeypatch):
    """Browser tests run only where Chromium can launch; they turn browser mode on."""
    if _chromium_problem:
        pytest.skip(f"Chromium unavailable: {_chromium_problem}")
    from app.core.config import settings

    monkeypatch.setattr(settings, "scrape_browser_enabled", True)


@pytest.fixture
def obey_robots(monkeypatch):
    """robots.txt is ignored by default; these tests turn obeying it back on."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "scrape_obey_robots", True, raising=False)
