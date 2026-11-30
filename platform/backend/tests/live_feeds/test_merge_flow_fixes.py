"""Re-saved feeds, the Merge page's "ready" and website-only merges (manual run, survey 2)."""
import itertools
from datetime import datetime, timezone

import pytest

from app.models import WebClean, WebMaster, WebRaw, WebTable
from app.modules.merging import survey as merge_survey
from app.modules.merging import web_join
from app.modules.merging.run import run_merge
from app.modules.web_warehouse import service as web_service

_surveys = itertools.count(3800)
AS_OF = datetime(2026, 11, 25, 3, tzinfo=timezone.utc)


def resaved_feed(db, survey, name="ABHAs Created"):
    """A feed saved again since its last clean: status "saved", a raw snapshot not yet cleaned."""
    t = WebTable(survey_id=survey, name=name, page_url="https://x", source_locator={},
                 kind="feed", status="saved", place_column="text",
                 indicator_meta={"value": {"name": "ABHA", "kind": "count"}})
    db.add(t); db.commit()
    for n, (level, place, state) in enumerate([("state", "Bihar", "Bihar"), ("district", "Gaya", "Bihar")]):
        db.add(WebRaw(survey_id=survey, web_table_id=t.id, row_number=n, place_text=place,
                      state_text=state, year_text="2026-2027", column_name="ABHA",
                      value_text="5", level=level, as_of=AS_OF))
    db.commit()
    return t


def test_building_master_cleans_a_resaved_feed_first(db):
    s = next(_surveys)
    t = resaved_feed(db, s)
    out = web_service.build_master(db, survey_id=s)
    db.expire_all()
    assert db.get(WebTable, t.id).status == "cleaned"
    assert db.query(WebMaster).filter_by(web_table_id=t.id).count() == 2
    assert out["skipped"] == []


def test_a_feed_saved_again_since_its_clean_is_not_ready(db):
    s = next(_surveys)
    t = resaved_feed(db, s)
    db.add(WebClean(survey_id=s, web_table_id=t.id, state_id=10, state_name="Bihar", year="2026-2027",
                    indicator="ABHA", value=5.0, matched=True, level="state", as_of=AS_OF))
    db.commit()
    (listed,) = web_service.list_tables(db, s)
    assert listed["mergeable"] is False and listed["reason"] == "not cleaned"


def test_one_district_website_table_alone_reaches_the_dashboard(db):
    s = next(_surveys)
    t = resaved_feed(db, s)
    web_service.build_master(db, survey_id=s)
    dataset, summary = run_merge(db, {"survey_id": s, "web_tables": [t.key], "connectors": []})
    assert dataset is not None, summary
    df = merge_survey.load_dashboard(db, s)
    assert len(df) == 1 and any(c.startswith("web_") for c in df.columns)


def test_a_feed_with_no_master_rows_is_refused_not_skipped(db):
    s = next(_surveys)
    t = resaved_feed(db, s)
    with pytest.raises(web_join.WebMergeError, match="no master rows"):
        web_join.load_web_frames(db, s, [t.key])
