"""Website sources: re-scan the page and re-import with the saved mapping (Task 9)."""
import pytest

from app.models import ScrapeFinding, ScrapeScan
from app.modules.scraping import importer, scan as scan_module, service as scraping_service
from app.modules.workflows.etl import web_refresh
from app.modules.workflows.etl.config import WebSource

LOC_A = {"kind": "table", "index": 0}
LOC_B = {"kind": "table", "index": 3}


def _source(*locators):
    return WebSource(key="nfhs", label="NFHS", page_url="https://example.org/nfhs",
                     tables=[{"locator": loc, "name": f"t{i}", "place_column": "District",
                              "state_name": "Bihar", "year": "2019-2020"}
                             for i, loc in enumerate(locators)])


@pytest.fixture
def fake_scraper(db, monkeypatch):
    calls = {"imports": [], "claims": []}

    def create_scan(db_, url, include_files, render="auto"):
        scan = ScrapeScan(url=url, status="running")
        db_.add(scan); db_.commit()
        calls["scan"] = scan
        return scan

    def run_scan(db_, scan_id, progress=None, fetcher=None):
        scan = calls["scan"]
        for position, loc in enumerate(calls.get("found", [])):
            db_.add(ScrapeFinding(scan_id=scan.id, position=position, kind="html_table",
                                  title=f"table {position}", locator=loc))
        scan.status = "done"
        db_.commit()
        return {"scan_id": scan.key}

    def claim(db_, scan_id, items):
        calls["claims"].append(items)

    def run_import(db_, scan_id, survey_id, items, progress=None):
        calls["imports"].append((survey_id, items))
        return {"items": [{"dataset_id": f"d{i}"} for i, _ in enumerate(items)]}

    monkeypatch.setattr(scraping_service, "create_scan", create_scan)
    monkeypatch.setattr(scan_module, "run_scan", run_scan)
    monkeypatch.setattr(importer, "claim_for_import", claim)
    monkeypatch.setattr(importer, "run_import", run_import)
    return calls


def test_all_tables_matched_and_imported(db, fake_scraper):
    fake_scraper["found"] = [LOC_A, LOC_B]
    out = web_refresh.refresh_web_source(db, 901, _source(LOC_A, LOC_B), lambda m: None)
    assert out.status == "fetched" and out.connector == "web"
    survey_id, items = fake_scraper["imports"][0]
    assert survey_id == 901 and [i["name"] for i in items] == ["t0", "t1"]
    assert items[0]["place_column"] == "District" and items[0]["year"] == "2019-2020"
    assert fake_scraper["claims"] == [items]
    assert out.dataset_ids == ["d0", "d1"]


def test_unmatched_table_needs_review(db, fake_scraper):
    fake_scraper["found"] = [LOC_A]
    out = web_refresh.refresh_web_source(db, 902, _source(LOC_A, LOC_B), lambda m: None)
    assert out.status == "needs_review"
    assert [i["name"] for i in fake_scraper["imports"][0][1]] == ["t0"]
    assert any("t1" in w and "not found" in w for w in out.warnings)


def test_nothing_matched_is_failed(db, fake_scraper):
    fake_scraper["found"] = [{"kind": "table", "index": 9}]
    out = web_refresh.refresh_web_source(db, 903, _source(LOC_A), lambda m: None)
    assert out.status == "failed" and fake_scraper["imports"] == []


def test_scan_failure_is_failed(db, fake_scraper, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("page blocked by firewall")

    monkeypatch.setattr(scan_module, "run_scan", broken)
    out = web_refresh.refresh_web_source(db, 904, _source(LOC_A), lambda m: None)
    assert out.status == "failed" and "firewall" in out.error
