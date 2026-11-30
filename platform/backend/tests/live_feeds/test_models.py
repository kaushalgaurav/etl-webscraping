"""Feed tables, levels and snapshot columns on the website warehouse (Task 6)."""
from datetime import datetime, timezone

import pytest
from sqlalchemy.exc import IntegrityError

from app.models import WebMaster, WebRaw, WebTable

AS_OF = datetime(2026, 11, 25, 3, 0, tzinfo=timezone.utc)


def test_feed_table_round_trip(db):
    t = WebTable(survey_id=2701, name="ABHA", page_url="https://dashboard.abdm.gov.in/abdm/",
                 source_locator={"source": "feed"}, kind="feed", level="state",
                 template={"url": "https://x", "method": "POST"},
                 indicator_meta={"value": {"name": "ABHA accounts", "kind": "count"}})
    db.add(t); db.commit()
    db.add(WebRaw(survey_id=2701, web_table_id=t.id, row_number=0, place_text="Bihar",
                  column_name="ABHA accounts", value_text="1", level="state", as_of=AS_OF))
    db.commit()
    fresh = db.get(WebTable, t.id)
    assert fresh.kind == "feed" and fresh.indicator_meta["value"]["kind"] == "count"
    raw = db.query(WebRaw).filter_by(web_table_id=t.id).one()
    assert raw.level == "state" and raw.as_of is not None


def test_static_table_defaults(db):
    t = WebTable(survey_id=2702, name="NFHS", page_url="https://x.gov.in", source_locator={})
    db.add(t); db.commit()
    assert t.kind == "table" and t.level is None


def test_master_place_key_unique(db):
    t = WebTable(survey_id=2703, name="ABHA", page_url="https://x", source_locator={}, kind="feed")
    db.add(t); db.commit()
    row = dict(survey_id=2703, web_table_id=t.id, state_id=10, year="2026-2027",
               indicator="ABHA accounts", value=1.0, level="state", place_key="s:10")
    db.add(WebMaster(**row)); db.commit()
    db.add(WebMaster(**{**row, "value": 2.0}))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
