"""Reports in Hindi: the job, the request field, the filters list and the translation memory API."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.models import ReportTranslation
from app.modules.dashboard_report import reports, sarvam, translation
from tests.dashboard_report.test_report_api import _survey
from tests.dashboard_report.test_report_job import FakeJob, FakePrinter, _files, _payload, env  # noqa: F401

client = TestClient(app)


class FakeSarvam:
    def __init__(self, fail: Exception | None = None):
        self.fail = fail

    def translate(self, text, target):
        if self.fail:
            raise self.fail
        return "हिंदी " + text

    def transliterate(self, text, target):
        return "स्थान"


@pytest.fixture
def hindi(db, monkeypatch):
    db.query(ReportTranslation).delete()   # every text goes to the fake service again
    db.commit()
    monkeypatch.setattr(settings, "sarvam_api_key", "test-key")
    fake = FakeSarvam()
    translation.set_client(fake)
    yield fake
    translation.set_client(None)


def test_hindi_job_prints_hindi_with_its_own_slug(db, env, hindi):  # noqa: F811
    reports.run_job(db, FakeJob(), _payload(places=[{"state": "Bihar"}], language="hi"), env["update"])
    entry = _files(env)[0]
    assert entry["status"] == "succeeded", entry
    assert entry["slug"] == "bihar-hi" and entry["language"] == "hi"
    page = FakePrinter.pages[-1]
    assert '<html lang="hi">' in page and "बिहार" in page and "एक नज़र में" in page


def test_english_job_is_marked_english(db, env):  # noqa: F811
    reports.run_job(db, FakeJob(), _payload(places=[{"state": "Bihar"}]), env["update"])
    entry = _files(env)[0]
    assert entry["slug"] == "bihar" and entry["language"] == "en"
    assert '<html lang="en">' in FakePrinter.pages[-1]


def test_translation_failure_fails_the_place_with_the_reason(db, env, hindi):  # noqa: F811
    hindi.fail = sarvam.SarvamError("Sarvam: the credit balance is empty; top up the Sarvam account.")
    reports.run_job(db, FakeJob(), _payload(places=[{"state": "Bihar"}], language="hi"), env["update"])
    entry = _files(env)[0]
    assert entry["status"] == "failed" and "credit balance" in entry["error"]


def test_hindi_without_the_report_browser_fails_the_place(db, env, hindi):  # noqa: F811
    FakePrinter.unavailable = True
    reports.run_job(db, FakeJob(), _payload(places=[{"state": "Bihar"}], language="hi"), env["update"])
    entry = _files(env)[0]
    assert entry["status"] == "failed" and "report browser" in entry["error"]


def test_hindi_request_without_a_key_is_refused(db, monkeypatch):
    monkeypatch.setattr(settings, "sarvam_api_key", None)
    s = _survey(db)
    resp = client.post("/dashboard-report/reports",
                       json={"survey_id": s, "places": [{"state": "Bihar"}], "language": "hi"})
    assert resp.status_code == 422 and "SARVAM_API_KEY" in resp.text
    unknown = client.post("/dashboard-report/reports",
                          json={"survey_id": s, "places": [{"state": "Bihar"}], "language": "xx"})
    assert unknown.status_code == 422 and "Unknown language" in unknown.text


def test_hindi_request_is_queued_with_its_language(db, monkeypatch):
    monkeypatch.setattr(settings, "sarvam_api_key", "test-key")
    from app.modules.jobs import service as jobs

    queued = {}
    monkeypatch.setattr(jobs, "enqueue", lambda db, kind, payload: queued.update(payload) or
                        type("J", (), {"id": "j1", "status": "queued"})())
    s = _survey(db)
    resp = client.post("/dashboard-report/reports",
                       json={"survey_id": s, "places": [{"state": "Bihar"}], "language": "hi"})
    assert resp.status_code == 202, resp.text
    assert queued["language"] == "hi" and resp.json()["language"] == "hi"


def test_filters_list_languages(db, monkeypatch):
    monkeypatch.setattr(settings, "sarvam_api_key", None)
    s = _survey(db)
    body = client.get(f"/dashboards/{s}/filters").json()
    assert body["languages"] == [{"code": "en", "name": "English", "english_name": "English"}]
    monkeypatch.setattr(settings, "sarvam_api_key", "test-key")
    codes = [lang["code"] for lang in client.get(f"/dashboards/{s}/filters").json()["languages"]]
    assert codes == ["en", "hi"]


def test_translation_memory_api(db, hindi):
    from app.modules.dashboard_report.languages import LANGUAGES
    from app.modules.dashboard_report.translations import Translator

    english = "Overall insights"
    Translator(db, LANGUAGES["hi"], hindi).text(english)
    listed = client.get("/dashboard-report/translations", params={"language": "hi", "q": english}).json()
    assert listed["translations"][0]["text"] == "हिंदी " + english
    tid = listed["translations"][0]["id"]
    fixed = client.patch(f"/dashboard-report/translations/{tid}", json={"text": "समग्र निष्कर्ष"})
    assert fixed.status_code == 200 and fixed.json()["origin"] == "person"
    assert client.patch(f"/dashboard-report/translations/{uuid.uuid4()}", json={"text": "x"}).status_code == 404
    assert client.patch(f"/dashboard-report/translations/{tid}", json={"text": "  "}).status_code == 422


def test_after_a_sarvam_failure_the_other_places_fail_without_calls(db, env, hindi):  # noqa: F811
    calls = []

    def boom(text, target):
        calls.append(text)
        raise sarvam.SarvamError("Sarvam could not be reached: ConnectionError.")

    hindi.translate = boom
    reports.run_job(db, FakeJob(), _payload(places=[{"state": "Bihar"}, {"state": "Kerala"}], language="hi"),
                    env["update"])
    files = _files(env)
    assert [f["status"] for f in files] == ["failed", "failed"]
    assert "could not be reached" in files[1]["error"]
    assert len(calls) == 1


def test_a_place_error_rolls_the_session_back(db, env, monkeypatch):  # noqa: F811
    rolled = []
    monkeypatch.setattr(db, "rollback", lambda: rolled.append(1))
    reports.run_job(db, FakeJob(), _payload(places=[{"state": "Atlantis"}]), env["update"])
    assert rolled


def test_hindi_needs_the_translation_table(monkeypatch):
    from app.modules.dashboard_report import languages

    monkeypatch.setattr(settings, "sarvam_api_key", "test-key")
    monkeypatch.setattr(languages, "_table_ready", lambda: False)
    with pytest.raises(languages.LanguageError, match="42103d6f5bfb"):
        languages.check("hi")
    assert [lang["code"] for lang in languages.public()] == ["en"]
