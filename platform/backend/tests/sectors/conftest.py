"""Sector tests run on the main app and its test database (tests/conftest.py). Builds are jobs on
the forecast worker; here they run at once, inside the request that queued them."""
from datetime import date

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def builds_run_at_once(monkeypatch):
    from app.modules.jobs import service as jobs
    from app.modules.sectors import pipeline

    monkeypatch.setattr(jobs._forecast_executor, "submit", lambda fn, *args: fn(*args))
    monkeypatch.setattr(pipeline, "today", lambda: date(2026, 12, 22))


@pytest.fixture
def client():
    from app.main import app

    return TestClient(app)


_ids = iter(range(70_000, 80_000))


@pytest.fixture
def sector_id():
    """A fresh sector id per test (the test database is shared by the whole run)."""
    return next(_ids)


DATA: dict[int, str] = {}            # sector -> the data the tests are working on


def at(sector) -> str:
    """The address of the sector's data under test."""
    return f"/sectors/{sector}/data/{DATA[sector]}"


def saved(db, sector):
    """The row of the sector's data under test."""
    from app.models.sectors import SecData
    from app.models.web_base import parse_key

    db.expire_all()
    return db.query(SecData).filter_by(external_id=parse_key(DATA[sector])).one()


def upload(client, sector, files, start=True, new=False, **extra):
    """PUT the sector if needed, upload `files` [(name, bytes)] through the local route, start. A later
    upload adds to the same data, unless `new`: then it becomes a data of its own."""
    client.put(f"/sectors/{sector}", json={"name": f"Sector {sector}", "topic": "health"})
    if sector in DATA and not new:
        extra["data_id"] = DATA[sector]
    body = client.post(f"/sectors/{sector}/uploads",
                       json={"files": [{"name": n, "size": len(b)} for n, b in files], **extra}).json()
    DATA[sector] = body["data_id"]
    for entry, (_name, content) in zip(body["files"], files):
        url = entry["upload"]["url"].split("/etl", 1)[-1].replace("http://testserver", "")
        assert client.post(url, files={"file": (entry["name"], content)}).status_code == 204
    if start:
        r = client.post(f"/sectors/{sector}/uploads/{body['upload_id']}/start")
        assert r.status_code == 202, r.text
    return client.get(at(sector)).json()


@pytest.fixture
def assistant():
    """use(FakeAssistant(...)) for one test."""
    from app.llm import client as llm

    yield lambda fake: (llm.set_client(fake), fake)[1]
    llm.set_client(None)
