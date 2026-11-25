"""Merge: district feed columns, dashboard_state, state values endpoint (Task 9)."""
import itertools
from datetime import datetime, timezone

import pandas as pd
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app.main import app
from app.models import WebMaster, WebTable
from app.modules.live_feeds import state_dashboard
from app.modules.merging import web_join
from app.modules.merging.run import run_merge

client = TestClient(app)
_surveys = itertools.count(3000)
AS_OF = datetime(2026, 11, 25, 3, tzinfo=timezone.utc)


def feed(db, survey, name, rows):
    """rows: (level, state_id, unique_id, value)"""
    t = WebTable(survey_id=survey, name=name, page_url="https://dashboard.nha.gov.in/public/",
                 source_locator={"source": "feed", "feed_url": f"https://x/{name}"}, kind="feed",
                 level="state", status="cleaned", place_column="text",
                 indicator_meta={"value": {"name": "cards", "kind": "count"}})
    db.add(t); db.commit()
    for level, sid, uid, value in rows:
        db.add(WebMaster(survey_id=survey, web_table_id=t.id, state_id=sid, unique_id=uid,
                         state_name="Bihar" if sid == 10 else "Assam",
                         district_name="Gaya" if uid else None, year="2026-2027",
                         indicator="cards", value=value, level=level,
                         place_key=f"s:{sid}" if level == "state" else f"d:{uid}", as_of=AS_OF))
    db.commit()
    return t


def test_state_feed_never_in_web_frames(db):
    s = next(_surveys)
    t = feed(db, s, "NHA cards", [("state", 10, None, 100.0), ("district", 10, 1020, 7.0)])
    frames, places = web_join.load_web_frames(db, s, [t.key])
    assert len(frames) == 1 and list(frames[0]["unique_id"]) == ["1020"] or \
        list(frames[0]["unique_id"]) == [1020]


def test_dashboard_state_rows(db):
    s = next(_surveys)
    feed(db, s, "NHA cards", [("state", 10, None, 100.0), ("state", 18, None, 50.0),
                              ("district", 10, 1020, 7.0)])
    assert state_dashboard.build(db, s) == 2
    rows = db.connection().execute(text("SELECT state_id, year, web_nha_cards_cards FROM dashboard_state "
                             "WHERE survey_id = :s ORDER BY state_id"), {"s": s}).fetchall()
    assert [tuple(r) for r in rows] == [(10, "2026-2027", 100.0), (18, "2026-2027", 50.0)]
    assert state_dashboard.build(db, s) == 2  # rebuilt, not stacked
    n = db.connection().execute(text("SELECT COUNT(*) FROM dashboard_state WHERE survey_id = :s"), {"s": s}).scalar()
    assert n == 2


def test_state_only_survey_skips_district_merge(db):
    s = next(_surveys)
    t = feed(db, s, "NHA cards", [("state", 10, None, 100.0)])
    dataset, summary = run_merge(db, {"survey_id": s, "web_tables": [t.key], "connectors": []})
    assert dataset is None and summary["state_rows"] == 1
    assert any("district merge skipped" in step for step in summary["steps"])


def test_district_feed_columns_in_dashboard_master(db):
    s = next(_surveys)
    a = feed(db, s, "ABDM abha", [("district", 10, 1020, 7.0), ("state", 10, None, 70.0)])
    b = feed(db, s, "NHA cards", [("district", 10, 1020, 3.0)])
    dataset, summary = run_merge(db, {"survey_id": s, "web_tables": [a.key, b.key], "connectors": []})
    df = pd.read_sql(text("SELECT * FROM dashboard_master WHERE survey_id = :s"), db.connection(),
                     params={"s": s})
    assert {"web_abdm_abha_cards", "web_nha_cards_cards"} <= set(df.columns)
    assert summary["state_rows"] == 1


def test_state_values_endpoint_latest_and_history(db):
    s = next(_surveys)
    feed(db, s, "NHA cards", [("state", 10, None, 100.0)])
    got = client.get("/warehouse/web/state-values", params={"survey_id": s}).json()
    assert got["values"][0]["state_name"] == "Bihar" and got["values"][0]["value"] == 100.0
    assert got["values"][0]["kind"] == "count" and got["values"][0]["table"] == "NHA cards"
