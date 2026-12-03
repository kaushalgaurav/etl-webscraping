"""Report jobs print on their own worker, never holding one of the two shared job workers."""
from app.modules.jobs import service as jobs


def test_report_jobs_use_their_own_single_worker(db, monkeypatch):
    sent = []
    monkeypatch.setattr(jobs._executor, "submit", lambda *a: sent.append("shared"))
    monkeypatch.setattr(jobs._report_executor, "submit", lambda *a: sent.append("reports"))
    jobs.enqueue(db, "state_reports", payload={"survey_id": 1})
    jobs.enqueue(db, "fetch", payload={"url": "https://example.org"})
    assert sent == ["reports", "shared"]
    assert jobs._report_executor._max_workers == 1
