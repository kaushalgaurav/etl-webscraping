"""Draft a refresh setup from a survey's past fetches (Task 6).

Job payloads below are shaped as POST /ingest/fetch stores them
(`FetchRequest.model_dump(mode="json")`) and as the HMIS crawl queues its
children (`replace_survey: False`).
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.models import Job, WebTable
from app.modules.workflows.etl.adopt import NothingToAdopt, draft_from_history

T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)
CENSUS_URL = "https://censusindia.gov.in/nada/index.php/api/"
HMIS_URL = "https://hmis.mohfw.gov.in/"


def _job(db, job_type, request, finished_at=T0, status="succeeded"):
    db.add(Job(job_type=job_type, status=status, result={"request": request},
               finished_at=finished_at))
    db.commit()


def _census(survey_id, **extra):
    return {"survey_id": survey_id, "type": "api", "url": CENSUS_URL, "level": "district",
            "state": None, "district": None, "urbrur": 0, **extra}


def _hmis(survey_id, **extra):
    return {"survey_id": survey_id, "type": "api", "url": HMIS_URL, "path": None,
            "batch_by": "year", "refresh": False, **extra}


def test_adopts_census_and_hmis_crawl(db):
    _job(db, "fetch", _census(501))
    _job(db, "hmis_crawl", _hmis(501))
    _job(db, "fetch", {"type": "api", "url": HMIS_URL, "survey_id": 501, "replace_survey": False,
                       "path": "Standard Reports/x/2024-2025", "name": "2024-2025"})
    config, state = draft_from_history(db, 501)
    by_key = {s.key: s for s in config.sources}
    assert len(config.sources) == 2
    policies = sorted((s.refresh for s in config.sources))
    assert policies == ["once", "recent_years"]
    hmis = next(s for s in config.sources if s.refresh == "recent_years")
    assert hmis.recent_years == 2 and hmis.request.get("path") is None
    assert set(state) == set(by_key)
    assert all(v["last_status"] == "fetched" and v["last_fetched_at"] for v in state.values())


def test_newest_job_wins_per_source(db):
    _job(db, "fetch", _census(502, urbrur=1), finished_at=T0)
    _job(db, "fetch", _census(502, urbrur=2), finished_at=T0 + timedelta(days=2))
    _job(db, "hmis_crawl", _hmis(502))
    config, state = draft_from_history(db, 502)
    census = [s for s in config.sources if s.refresh == "once"]
    assert len(census) == 1 and census[0].request["urbrur"] == 2
    assert state[census[0].key]["last_fetched_at"].startswith("2026-11-03")


def test_only_the_newest_census_fetch_is_adopted(db):
    # Survey 1 on a real machine: all India in early November, then Bihar.
    # Each Census fetch replaced the survey's Census rows, so only Bihar is
    # in the data, and a setup may hold one Census source.
    _job(db, "fetch", _census(503, state=10), finished_at=T0 + timedelta(days=22))
    _job(db, "fetch", _census(503), finished_at=T0)
    _job(db, "fetch", _census(503, level="subdistrict"), finished_at=T0 + timedelta(days=5))
    _job(db, "hmis_crawl", _hmis(503))
    config, state = draft_from_history(db, 503)
    census = [s for s in config.sources if s.request["url"] == CENSUS_URL]
    assert len(census) == 1
    assert census[0].key == "census" and census[0].request["state"] == 10
    assert state["census"]["last_fetched_at"].startswith("2026-11-23")
    assert len(config.sources) == 2


def test_adopts_web_tables_grouped_by_page(db):
    _job(db, "hmis_crawl", _hmis(503))
    for name, page in (("t1", "https://a.example/p"), ("t2", "https://a.example/p"),
                       ("t3", "https://b.example/q")):
        db.add(WebTable(survey_id=503, name=name, page_url=page,
                        source_locator={"kind": "table", "index": 0}, place_column="District",
                        state_name="Bihar", year="2019-2020", kept_columns=["A", "B"]))
    db.commit()
    config, _ = draft_from_history(db, 503)
    web = [s for s in config.sources if s.kind == "web"]
    assert sorted(len(s.tables) for s in web) == [1, 2]
    page_a = next(s for s in web if s.page_url == "https://a.example/p")
    assert page_a.refresh == "once"
    assert {t.name for t in page_a.tables} == {"t1", "t2"}
    assert page_a.tables[0].columns == ["A", "B"]


def test_other_surveys_ignored(db):
    _job(db, "fetch", _census(504))
    _job(db, "hmis_crawl", _hmis(504))
    _job(db, "fetch", _census(505))
    _job(db, "fetch", _census(504), status="failed")
    config, _ = draft_from_history(db, 504)
    assert len(config.sources) == 2
    assert all(s.request["survey_id"] == 504 for s in config.sources)


def test_csv_source_is_once(db):
    """Generic CSV/API sources land in their own tables, not on the dashboard, so
    re-pulling them every night would only pile up unused tables."""
    _job(db, "fetch", _census(506))
    _job(db, "hmis_crawl", _hmis(506))
    _job(db, "fetch", {"survey_id": 506, "type": "csv", "url": "https://data.example.org/x.csv"})
    config, _ = draft_from_history(db, 506)
    csv = next(s for s in config.sources if s.request["type"] == "csv")
    assert csv.refresh == "once"


def test_nothing_found_raises(db):
    with pytest.raises(NothingToAdopt):
        draft_from_history(db, 99999)


def test_only_the_newest_hmis_fetch_is_adopted(db):
    # End-to-end test 2026-11-25: Bihar, then Meghalaya, then all states. Each HMIS
    # fetch replaced the survey's HMIS rows, so only the all-states one is in the data.
    _job(db, "fetch", _hmis(504, path="Standard Reports/x/2019-2020/MonthUpToMarch/Bihar"), finished_at=T0)
    _job(db, "fetch", _hmis(504, path="Standard Reports/x/2019-2020/MonthUpToMarch/Meghalaya"),
         finished_at=T0 + timedelta(minutes=1))
    _job(db, "fetch", _hmis(504, path="Standard Reports/x/2019-2020/MonthUpToMarch"),
         finished_at=T0 + timedelta(minutes=9))
    _job(db, "fetch", _census(504))
    config, _ = draft_from_history(db, 504)
    hmis = [s for s in config.sources if s.request["url"] == HMIS_URL]
    assert len(hmis) == 1 and hmis[0].request["path"].endswith("MonthUpToMarch")
    assert len(config.sources) == 2
