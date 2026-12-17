"""End-to-end tests: every step goes through the HTTP routes, and background jobs run on the
spot (in the same process) so a test can read a job's result right after the call that queued it.

Nothing real is reached: the Chronos worker is a fake backend unless a test asks for the real
one, S3 is the local folder, the model key is blank (see tests/conftest.py)."""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.dashboard import context as dashboard_context
from app.modules.forecast import runner, series
from app.modules.jobs import service as jobs_service
from tests.forecast.conftest import FakeBackend
from tests.uploads.conftest import no_uploads  # noqa: F401  (autouse: each test starts with no upload rows)


@pytest.fixture(autouse=True)
def inline_jobs(monkeypatch):
    """`enqueue` normally hands the job to a thread pool; here it runs before `enqueue` returns."""
    def now(fn, *args, **kwargs):
        fn(*args, **kwargs)
    for pool in (jobs_service._executor, jobs_service._forecast_executor, jobs_service._report_executor):
        monkeypatch.setattr(pool, "submit", now)


@pytest.fixture(autouse=True)
def _today_is_mid_2020(monkeypatch):
    """Helper surveys end in 2019-2020, so 2020-2021 is the year to estimate."""
    monkeypatch.setattr(series, "today", lambda: date(2020, 6, 1))


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def fake_backend():
    backend = FakeBackend()
    backend.auto = True           # each estimate: last value, 10% either side
    runner.set_backend(backend)
    yield backend
    runner.set_backend(None)


@pytest.fixture(autouse=True)
def forecast_on(monkeypatch):
    """Estimates are queued after a merge only when enabled; the fake backend answers them."""
    from app.core.config import settings
    monkeypatch.setattr(settings, "forecast_enabled", True)
    monkeypatch.setattr(settings, "forecast_python", "fake-python")
    monkeypatch.setattr(runner, "check_available", lambda: None)


@pytest.fixture(autouse=True)
def _fresh_dashboard_cache():
    """The dashboard keeps recent surveys' contexts in memory; each test starts without them."""
    dashboard_context._cache.clear()
    yield
    dashboard_context._cache.clear()
