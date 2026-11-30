"""Reading a feed reply into rows: place field, level, indicators, kind (Task 4)."""
import json
from pathlib import Path

from app.modules.live_feeds import detect

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text())


def test_state_level_abdm():
    rows = detect.read_rows(load("abdm_statewise.json"), "$.list", state_id=None)
    assert rows.level == "state" and rows.place_field == "text"
    assert set(rows.indicators) == {"value"}  # hfrTotal / hprTotal / value2 are empty strings
    assert rows.indicators["value"] == "count"
    bihar = next(r for r in rows.rows if r["state_id"] == 10)
    assert bihar["unique_id"] is None and bihar["values"]["value"] > 1_000_000
    assert len(rows.rows) >= 34


def test_district_level_bihar_drops_not_yet_updated():
    rows = detect.read_rows(load("abdm_bihar.json"), "$.list", state_id=10)
    assert rows.level == "district"
    assert "Not Yet Updated" in rows.dropped
    assert all(r["unique_id"] and r["state_id"] == 10 for r in rows.rows)
    assert len(rows.rows) >= 35


def test_nha_district_reply_with_empty_second_value():
    rows = detect.read_rows(load("nha_trend_bihar.json"), "$.list", state_id=10)
    assert rows.level == "district" and set(rows.indicators) == {"value"}


def test_kind_by_name_and_by_range():
    assert detect.kind_of("coverage_percent", [10.0, 20.0]) == "rate"
    assert detect.kind_of("value", [12.5, 40.2, 99.0]) == "rate"
    assert detect.kind_of("value", [120.0, 40.0, 7.0]) == "count"
    assert detect.kind_of("value", [-3.0, 4.5, 250.7]) == "unknown"


def test_no_level_when_places_unmatched():
    payload = {"list": [{"text": "Doctor", "value": "5"}, {"text": "Nurse", "value": "7"}]}
    rows = detect.read_rows(payload, "$.list", state_id=None)
    assert rows.level is None and rows.rows == []


def test_path_into_nested_list():
    payload = {"data": {"items": [{"name": "Bihar", "n": "1"}, {"name": "Assam", "n": "2"},
                                  {"name": "Kerala", "n": "3"}]}}
    rows = detect.read_rows(payload, "$.data.items", state_id=None)
    assert rows.level == "state" and rows.place_field == "name" and rows.indicators == {"n": "count"}
