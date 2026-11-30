"""Saving a feed finding with no column choices; dated snapshots (Task 7)."""
import itertools
import json
import uuid

import pandas as pd
import pytest

from app.models import ScrapeFinding, ScrapeScan, WebRaw, WebTable
from app.models.common import utcnow
from app.modules.live_feeds import discover
from app.modules.live_feeds.snapshot import financial_year
from app.modules.scraping import importer, store
from app.modules.scraping.service import ScanRequestError

from .conftest import FakeFetcher, fixture_text, state_of

ABDM = "https://dashboard.abdm.gov.in/abdmservice/api/dashboard/healthstatewise/1.0"
HITS = json.dumps({"microsite": "A", "type": "HITS", "state_code": "", "district_code": "", "rpttype": ""})
_surveys = itertools.count(2800)


def abdm_handler(method, url, body, headers):
    code = state_of(body)
    if code == "17":
        return 500, "{}"
    return 200, fixture_text("abdm_bihar.json" if code == "10" else "abdm_statewise.json")


@pytest.fixture
def fetcher(monkeypatch):
    f = FakeFetcher(abdm_handler)
    monkeypatch.setattr(importer, "feed_fetcher", lambda: f)
    return f


def feed_finding(db, tmp_path, monkeypatch, *, drill=True, live=True):
    monkeypatch.setattr("app.core.config.settings.scrape_dir", tmp_path)
    scan = ScrapeScan(url="https://dashboard.abdm.gov.in/abdm/", options={}, status="done")
    db.add(scan); db.commit()
    payload = json.loads(fixture_text("abdm_statewise.json"))
    locator = {"source": "feed", "feed_url": ABDM, "path": "$.list", "pages": 1,
               "request": {"method": "POST", "body": HITS,
                           "headers": {"content-type": "application/json"}}}
    signals = {}
    if live:
        signals["live"] = discover.describe(locator, payload, [], FakeFetcher(abdm_handler))
        if not drill:
            signals["live"]["template"]["state_param"] = None
            signals["live"]["drill"] = False
    df = pd.json_normalize(payload["list"])
    fid = uuid.uuid4()
    finding = ScrapeFinding(external_id=fid, scan_id=scan.id, position=1, kind="feed",
                            title="Data feed healthstatewise", locator=locator,
                            rows=len(df), columns=df.shape[1],
                            column_names=list(df.columns), signals=signals,
                            storage_path=store.write_table(scan.key, str(fid), df))
    db.add(finding); db.commit()
    return scan, finding


def test_save_feed_without_pickers(db, tmp_path, monkeypatch, fetcher):
    scan, finding = feed_finding(db, tmp_path, monkeypatch, drill=False)
    survey = next(_surveys)
    out = importer.run_import(db, scan.key, survey, [{"finding_id": finding.key}])
    table = db.query(WebTable).filter_by(survey_id=survey).one()
    assert table.kind == "feed" and table.level == "state" and table.year is None
    assert table.template["url"] == ABDM and "token" in table.template
    raws = db.query(WebRaw).filter_by(web_table_id=table.id).all()
    assert raws and all(r.level == "state" and r.as_of is not None for r in raws)
    assert {r.year_text for r in raws} == {financial_year(utcnow())}
    assert out["items"][0]["rows"] == len({r.place_text for r in raws})
    assert fetcher.calls == []  # no drill-down: the staged default view is enough


def test_save_feed_district_loop_writes_both_levels(db, tmp_path, monkeypatch, fetcher):
    scan, finding = feed_finding(db, tmp_path, monkeypatch)
    survey = next(_surveys)
    out = importer.run_import(db, scan.key, survey, [{"finding_id": finding.key}])
    table = db.query(WebTable).filter_by(survey_id=survey).one()
    levels = {r.level for r in db.query(WebRaw).filter_by(web_table_id=table.id)}
    assert levels == {"state", "district"}
    district = db.query(WebRaw).filter_by(web_table_id=table.id, level="district").first()
    assert district.state_text == "Bihar"
    assert "17" in out["items"][0]["states_failed"] and len(fetcher.calls) == 35


def test_indicator_rename_and_kind_kept(db, tmp_path, monkeypatch, fetcher):
    scan, finding = feed_finding(db, tmp_path, monkeypatch, drill=False)
    survey = next(_surveys)
    importer.run_import(db, scan.key, survey, [{"finding_id": finding.key, "name": "ABHA",
        "indicators": {"value": {"name": "ABHA accounts", "kind": "count"}}}])
    table = db.query(WebTable).filter_by(survey_id=survey).one()
    assert table.name == "ABHA"
    assert table.indicator_meta == {"value": {"name": "ABHA accounts", "kind": "count"}}
    assert {r.column_name for r in db.query(WebRaw).filter_by(web_table_id=table.id)} == {"ABHA accounts"}


def test_save_again_appends_snapshot_not_replaces(db, tmp_path, monkeypatch, fetcher):
    survey = next(_surveys)
    scan, finding = feed_finding(db, tmp_path, monkeypatch, drill=False)
    importer.run_import(db, scan.key, survey, [{"finding_id": finding.key}])
    scan2, finding2 = feed_finding(db, tmp_path, monkeypatch, drill=False)
    importer.run_import(db, scan2.key, survey, [{"finding_id": finding2.key}])
    table = db.query(WebTable).filter_by(survey_id=survey).one()
    snapshots = {r.as_of for r in db.query(WebRaw).filter_by(web_table_id=table.id)}
    assert len(snapshots) == 2


def test_unconfident_feed_still_needs_year(db, tmp_path, monkeypatch, fetcher):
    scan, finding = feed_finding(db, tmp_path, monkeypatch, live=False)
    with pytest.raises(ScanRequestError):
        importer.claim_for_import(db, scan.key, [{"finding_id": finding.key}])


def test_search_results_never_send_the_template(db, tmp_path, monkeypatch, fetcher):
    from app.modules.scraping import service
    scan, finding = feed_finding(db, tmp_path, monkeypatch)
    got = service.scan_results(db, scan.key) if hasattr(service, "scan_results") else None
    if got is None:
        from fastapi.testclient import TestClient
        from app.main import app
        got = TestClient(app).get(f"/scrape/scans/{scan.key}").json()
    live = next(t for t in got["tables"] if t["finding_id"] == finding.key)["signals"]["live"]
    assert "template" not in live and live["replay"] == "http" and live["level"] == "state"


def test_import_item_accepts_indicators():
    from app.modules.scraping.schemas import ImportItem
    item = ImportItem(finding_id="x", indicators={"value": {"name": "ABHA", "kind": "count",
                                                            "keep": True}})
    assert item.model_dump()["indicators"]["value"]["name"] == "ABHA"


def test_save_with_no_choices_uses_the_page_names(db, tmp_path, monkeypatch, fetcher):
    scan, finding = feed_finding(db, tmp_path, monkeypatch)
    live = dict(finding.signals["live"])
    live["labels"] = {"value": {"name": "ABHA accounts", "how": "page"}}
    live["suggested_name"] = "Ayushman Bharat Health Accounts"
    finding.signals = {"live": live}
    db.commit()
    survey = next(_surveys)
    importer.run_import(db, scan.key, survey, [{"finding_id": finding.key}])
    table = db.query(WebTable).filter_by(survey_id=survey).one()
    assert table.name == "Ayushman Bharat Health Accounts"
    assert table.indicator_meta == {"value": {"name": "ABHA accounts", "kind": "count"}}


def test_saving_again_with_new_figure_names_renames_the_stored_snapshots(db, tmp_path, monkeypatch, fetcher):
    scan, finding = feed_finding(db, tmp_path, monkeypatch)
    survey = next(_surveys)
    importer.run_import(db, scan.key, survey, [{"finding_id": finding.key}])  # figure "value"
    scan2, finding2 = feed_finding(db, tmp_path, monkeypatch)
    importer.run_import(db, scan2.key, survey, [{"finding_id": finding2.key, "indicators": {
        "value": {"name": "ABHA accounts", "kind": "count"}}}])
    table = db.query(WebTable).filter_by(survey_id=survey).one()
    names = {r.column_name for r in db.query(WebRaw).filter_by(web_table_id=table.id)}
    assert names == {"ABHA accounts"}
