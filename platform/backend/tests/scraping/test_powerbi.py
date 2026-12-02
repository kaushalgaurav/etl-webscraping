"""Power BI "publish to web" reports embedded in a page: the browser keeps the
report's querydata replies and each visual becomes a table."""
import json

import pytest

from app.models import ScrapeFinding
from app.modules.scraping import discover_browser, feeds, powerbi

from tests.scraping import helpers

QUERY = "/public/reports/querydata"
URL = "https://wabi-india-central-a-primary-api.analysis.windows.net" + QUERY + "?synchronous=true"


def request(*visuals) -> str:
    return json.dumps({"queries": [{"ApplicationContext": {"DatasetId": "ds", "Sources": [
        {"ReportId": "rep-1", "VisualId": v}]}} for v in visuals]})


def result(select, ds) -> dict:
    return {"result": {"data": {"descriptor": {"Select": select}, "dsr": {"DS": [ds]}}}}


def reply(*results) -> bytes:
    return json.dumps({"results": list(results)}).encode()


DISTRICT_TABLE = result(
    [{"Value": "G0", "Name": "Staff.District"}, {"Value": "G1", "Name": "Staff.Facility"},
     {"Value": "M0", "Name": "Sum(Staff.MBBS)"}, {"Value": "M1", "Name": "CountNonNull(Staff.ANM)"}],
    {"IC": True, "ValueDicts": {"D0": ["Ri Bhoi", "East Garo Hills"], "D1": ["Nongpoh CHC", "Umsning PHC", "Williamnagar CHC"]},
     "PH": [{"DM0": [{"S": [{"N": "A0", "T": 4}, {"N": "A1", "T": 4}], "C": [9, 6]}]},
            {"DM1": [
                {"S": [{"N": "G0", "T": 1, "DN": "D0"}, {"N": "G1", "T": 1, "DN": "D1"},
                       {"N": "M0", "T": 4}, {"N": "M1", "T": 4}], "C": [0, 0, 4, 2]},
                {"C": [1, 3], "R": 1, "Ø": 4},       # same district (R bit 0), MBBS missing (Ø bit 2)
                {"C": [1, 2, 5, 1]}]}]})
CARD = result([{"Value": "M0", "Name": "Sum(Maindata.Specialist)"}],
              {"IC": True, "PH": [{"DM0": [{"S": [{"N": "M0", "T": 4}], "M0": 10}]}]})
MATRIX = result(  # rows: district; columns: qualification; cells: count; last cell = row total
    [{"Value": "G0", "Name": "T.District"}, {"Value": "G1", "Name": "T.Qualification"},
     {"Value": "M0", "Name": "Sum(T.Number)"}],
    {"IC": True, "SH": [{"DM2": [{"S": [{"N": "G1", "T": 1}], "G1": "AYUSH"}, {"G1": "Dental"}, {"G1": "MBBS"}]}],
     "PH": [{"DM0": [
         {"S": [{"N": "G0", "T": 1}], "G0": "Ri Bhoi",
          "X": [{"S": [{"N": "M0", "T": 4}], "M0": 2}, {"I": 2, "R": 1}, {"I": 3, "S": [{"N": "A0", "T": 4}], "A0": 4}]},
         {"G0": "East Garo Hills", "X": [{"M0": 1}, {"M0": 3}, {"M0": 5}, {"A0": 9}]}]}]})


def by_visual(body=None, req=None):
    body = body if body is not None else reply(DISTRICT_TABLE, CARD)
    return {t.locator["visual"]: t for t in powerbi.tables(URL, req or request("tbl", "card"), body)}


def test_data_replies_are_recognised():
    assert powerbi.is_data_reply(URL)
    assert powerbi.is_data_reply("https://wabi-west-europe-b-primary-api.analysis.windows.net" + QUERY)
    assert not powerbi.is_data_reply("https://wabi-x.analysis.windows.net/public/reports/conceptualschema")
    assert powerbi.is_powerbi_url("https://pbivisuals.powerbi.com/approvedResources.json")
    assert powerbi.is_powerbi_url("https://js.monitor.azure.com/scripts/b/ai.config.1.cfg.json")
    assert not powerbi.is_powerbi_url("https://example.org/api/rows")


def test_a_table_visual_is_decoded_with_repeats_nulls_and_lookups():
    table = by_visual()["tbl"]
    assert list(table.df.columns) == ["District", "Facility", "MBBS", "Count of ANM"]
    assert table.df.astype(object).where(table.df.notna(), None).to_dict("records") == [
        {"District": "Ri Bhoi", "Facility": "Nongpoh CHC", "MBBS": 4, "Count of ANM": 2},
        {"District": "Ri Bhoi", "Facility": "Umsning PHC", "MBBS": None, "Count of ANM": 3},
        {"District": "East Garo Hills", "Facility": "Williamnagar CHC", "MBBS": 5, "Count of ANM": 1}]
    assert table.kind == "rendered_table"
    assert table.locator == {"source": "powerbi", "report": "rep-1", "visual": "tbl"}
    assert table.title == "Power BI · District, Facility, MBBS, Count of ANM"


def test_cards_are_one_figures_table():
    tables = by_visual(reply(DISTRICT_TABLE, CARD, CARD), request("tbl", "card", "card2"))
    assert tables[powerbi.FIGURES].df.to_dict("records") == [{"Specialist": 10}]  # same figure twice: once
    assert "card" not in tables


def test_matrix_becomes_one_row_per_cell_and_is_checked_against_its_totals():
    table = by_visual(reply(MATRIX), request("mx"))["mx"]
    assert table.df.to_dict("records") == [
        {"District": "Ri Bhoi", "Qualification": "AYUSH", "Number": 2},
        {"District": "Ri Bhoi", "Qualification": "MBBS", "Number": 2},
        {"District": "East Garo Hills", "Qualification": "AYUSH", "Number": 1},
        {"District": "East Garo Hills", "Qualification": "Dental", "Number": 3},
        {"District": "East Garo Hills", "Qualification": "MBBS", "Number": 5}]
    wrong = json.loads(json.dumps(MATRIX))
    wrong["result"]["data"]["dsr"]["DS"][0]["PH"][0]["DM0"][1]["X"][3]["A0"] = 99  # total doesn't add up
    assert by_visual(reply(wrong), request("mx")) == {}  # never a wrong guess


def test_a_cut_short_table_says_so():
    short = json.loads(json.dumps(DISTRICT_TABLE))
    short["result"]["data"]["dsr"]["DS"][0]["IC"] = False
    table = by_visual(reply(short), request("tbl"))["tbl"]
    assert table.title.endswith("(first 3 rows only)")
    assert table.extra_signals == {"partial_rows": True}


def test_unreadable_replies_give_nothing():
    assert powerbi.tables(URL, request("x"), b"not json") == []
    assert powerbi.tables(URL, None, reply({"error": "x"})) == []


def test_same_visual_is_found_again_on_refresh():
    assert feeds.locator_matches(by_visual()["tbl"].locator, by_visual()["tbl"].locator)


@pytest.mark.browser
def test_search_reads_an_embedded_power_bi_report(db, httpserver, loopback_ok, browser_ok):
    helpers.serve(httpserver)
    httpserver.expect_request(QUERY, method="POST").respond_with_data(
        reply(DISTRICT_TABLE, CARD), content_type="text/plain; charset=utf-8")
    httpserver.expect_request("/view").respond_with_data(
        f"<html><body><script>fetch('{QUERY}?synchronous=true', {{method: 'POST', "
        f"body: JSON.stringify({request('tbl', 'card')})}})</script></body></html>", content_type="text/html")
    httpserver.expect_request("/dash").respond_with_data(
        '<html><body><h1>HRH</h1><iframe src="/view"></iframe></body></html>', content_type="text/html")
    scan = helpers.run(db, httpserver.url_for("/dash"), loopback_ok, render="always")
    found = {f.locator.get("visual"): f for f in db.query(ScrapeFinding).filter_by(scan_id=scan.id)
             if (f.locator or {}).get("source") == "powerbi"}
    assert set(found) == {"tbl", powerbi.FIGURES}
    assert found["tbl"].rows == 3 and found["tbl"].column_names[:2] == ["District", "Facility"]


def test_power_bi_settings_files_are_not_feeds():
    class R:
        url = "https://pbivisuals.powerbi.com/approvedResources.json"
        status = 200
        headers = {"content-type": "application/json"}
        request = type("Q", (), {"resource_type": "fetch"})()
    assert not discover_browser._looks_like_feed(R())
