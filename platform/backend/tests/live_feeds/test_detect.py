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


def test_rows_wrapped_in_one_key_are_read_like_plain_rows():
    # Same path the Search stored for the table (files.record_arrays sees through the wrapper).
    payload = {"result": [{"data": {"children": [
        {"data": {"name": "Bihar", "n": 1}}, {"data": {"name": "Assam", "n": 2}},
        {"data": {"name": "Kerala", "n": 3}}]}}]}
    assert detect.records_at(payload, "$.result[0].data.children")[0] == {"name": "Bihar", "n": 1}
    rows = detect.read_rows(payload, "$.result[0].data.children", state_id=None)
    assert rows.level == "state" and rows.place_field == "name" and len(rows.rows) == 3


# A one-state dashboard listing its own districts (meghealth.in, Meghalaya), as the
# ViewZen feed sends it: upper-case names, 5 of 11 districts formed after 2011.
MEGHEALTH = {"result": [{"data": {"children": [
    {"MOTHER_DISTRICT": name, "TEEN_MOTHERS": n, "AVG_ANC": 3.1}
    for name, n in (("EAST KHASI HILLS", 504), ("WEST KHASI HILLS", 320), ("WEST GARO HILLS", 614),
                    ("RI BHOI", 299), ("EAST GARO HILLS", 148), ("SOUTH GARO HILLS", 128),
                    ("WEST JAINTIA HILLS", 210), ("NORTH GARO HILLS", 90), ("SOUTH WEST GARO HILLS", 80),
                    ("EAST JAINTIA HILLS", 70), ("SOUTH WEST KHASI HILLS", 60), ("NA", 1))]}}]}


def test_one_state_site_lists_its_own_districts():
    rows = detect.read_rows(MEGHEALTH, "$.result[0].data.children", state_id=None)
    assert rows.level == "district" and rows.place_field == "MOTHER_DISTRICT"
    assert rows.state_id == 17  # Meghalaya, found from the names alone
    # Post-2011 districts are in the district list too (and West Jaintia Hills is
    # the renamed Jaintia Hills).
    assert {r["place_text"] for r in rows.rows} == {
        "EAST KHASI HILLS", "WEST KHASI HILLS", "WEST GARO HILLS", "RI BHOI", "EAST GARO HILLS",
        "SOUTH GARO HILLS", "NORTH GARO HILLS", "SOUTH WEST GARO HILLS", "SOUTH WEST KHASI HILLS",
        "EAST JAINTIA HILLS", "WEST JAINTIA HILLS"}
    assert all(r["state_id"] == 17 and r["unique_id"] for r in rows.rows)
    assert "NA" in rows.dropped  # not a district: named, never guessed
    assert set(rows.indicators) == {"TEEN_MOTHERS", "AVG_ANC"}


def test_one_state_needs_most_names_to_be_its_districts():
    few = {"list": [{"name": n, "v": 1} for n in ("Patna", "Mumbai", "Chennai", "Kolkata", "X", "Y", "Z")]}
    assert detect.read_rows(few, "$.list", state_id=None).level is None
    assert detect.one_state_districts(["Patna", "Gaya"]) is None  # fewer than 3


def test_state_list_still_wins_over_one_state_districts():
    rows = detect.read_rows(load("abdm_statewise.json"), "$.list", state_id=None)
    assert rows.level == "state" and rows.state_id is None


def test_copied_figures_and_doc_count_are_dropped():
    payload = {"list": [
        {"d": "EAST KHASI HILLS", "0bf463c9-bc87-42a9-9a11-c58d07510798": 1.5, "AVG_ANC": 1.5,
         "X-doc_count": 10, "TEEN": 4},
        {"d": "WEST KHASI HILLS", "0bf463c9-bc87-42a9-9a11-c58d07510798": 2.5, "AVG_ANC": 2.5,
         "X-doc_count": 12, "TEEN": 5},
        {"d": "RI BHOI", "0bf463c9-bc87-42a9-9a11-c58d07510798": 3.5, "AVG_ANC": 3.5,
         "X-doc_count": 9, "TEEN": 6}]}
    rows = detect.read_rows(payload, "$.list", state_id=None)
    assert rows.level == "district" and set(rows.indicators) == {"AVG_ANC", "TEEN"}


def test_suggested_names_that_are_places_or_codes_are_refused():
    from app.modules.live_feeds.naming import sensible_name
    live = {"dropped": ["NORTH GARO HILLS"]}
    assert sensible_name("AVG ANC (Delivered)", live)
    assert not sensible_name("RI BHOI", live)
    assert not sensible_name("NORTH GARO HILLS", live)
    assert not sensible_name("Meghalaya", live)
    assert not sensible_name("6abcd623571ffbd17ec28680 data", live)
    assert not sensible_name("3rd Trimester", live)
    assert not sensible_name("", live)
    assert not sensible_name("MOTHER DISTRICT", {"place_field": "MOTHER_DISTRICT"})


def test_readable_field_names_and_bad_guesses_dropped():
    from app.modules.live_feeds.naming import keep_sensible_figure_names, readable_field
    assert readable_field("AVG_ANC_1ST_TRI") == "Average ANC 1st trimester"
    assert readable_field("MEG_MOTHER_PREGNANCY_DETAILS-pregnancy_id-countdistinct") == "Pregnancy id"
    live = {"place_field": "MOTHER_DISTRICT", "labels": {
        "A": {"name": "Left Accent — Avg. ANCs", "how": "assistant"},
        "B": {"name": "Left Accent — Avg. ANCs", "how": "assistant"},
        "C": {"name": "WEST KHASI HILLS", "how": "assistant"},
        "D": {"name": "MOTHER DISTRICT", "how": "assistant"},
        "E": {"name": "Teen mothers", "how": "assistant"},
        "F": {"name": "# of Mothers", "how": "page"},
        "G": {"name": "RI BHOI", "how": "page"},
        "H": {"name": "1st Trimester — Delivered", "how": "page"}}}
    keep_sensible_figure_names(live)
    assert set(live["labels"]) == {"E", "F"}
