"""Tableau dashboards (Tableau Public or a Tableau Server) embedded in a page: the
browser keeps Tableau's data reply and each chart (worksheet) becomes a table."""
import json

import pytest

from app.models import ScrapeFinding
from app.modules.scraping import feeds, tableau

from tests.scraping import helpers

BOOT = "/vizql/w/Diag_WB/v/Dashboard/bootstrapSession/sessions/ABC-0:0"
DISTRICTS = ["Ri Bhoi", "East Khasi Hills", "West Garo Hills"]


def _column(caption, friendly, role, dtype, index):
    return {"fn": f"[ds].[x:{caption}]", "fieldCaption": caption, "userFriendlyFieldCaption": friendly,
            "fieldRole": role, "dataType": dtype, "paneIndices": [0], "columnIndices": [index]}


def _sheet(columns, values):
    """columns: [(caption, friendly, role, dtype)], values: per column its indices."""
    viz = [{"fn": "[system:visual].[tuple_id]", "paneIndices": [0], "columnIndices": [0]}]
    viz += [_column(*c, index=i + 1) for i, c in enumerate(columns)]
    panes = [{"valueIndices": list(range(len(values[0]))), "aliasIndices": []}]
    panes += [{"valueIndices": v, "aliasIndices": []} for v in values]
    return {"presModelHolder": {"genVizDataPresModel": {"paneColumnsData": {
        "vizDataColumns": viz, "paneColumnsList": [{"vizPaneColumns": panes}]}}}}


def reply(**override) -> bytes:
    """A bootstrap reply shaped like Tableau's: "<length>;<json><length>;<json>"."""
    data = {"integer": [396859, 1106130, 2317958, 3820947], "real": [0.10, 0.29, 0.61, 0.988],
            "cstring": DISTRICTS + ["Trend", "%null%"]}
    sheets = {
        "4": _sheet([("District", "District", "dimension", "cstring"),
                     ("SUM(No. of Test)", "No. of Test", "measure", "integer"),
                     ("SUM(No. of Test)", "% of Total No. of Test", "measure", "real")],
                    [[0, 1, 2], [0, 1, 2], [0, 1, 2]]),
        "1": _sheet([("SUM(No. of Test)", "No. of Test", "measure", "integer")], [[3]]),
        "14": _sheet([("AGG(Reporting Coverage)", "Reporting Coverage", "measure", "real")], [[3]]),
        "11": _sheet([("Trend", "Trend", "dimension", "cstring")], [[3]]),  # a caption, no data
        **override}
    first = {"sheetName": "Dashboard", "worldUpdate": {}}
    second = {"secondaryInfo": {"presModelMap": {
        "dataDictionary": {"presModelHolder": {"genDataDictionaryPresModel": {"dataSegments": {
            "0": {"dataColumns": [{"dataType": k, "dataValues": v} for k, v in data.items()]}}}}},
        "vizData": {"presModelHolder": {"genPresModelMapPresModel": {"presModelMap": sheets}}}}}}
    text = "".join(f"{len(s)};{s}" for s in (json.dumps(first), json.dumps(second)))
    return text.encode()


def by_sheet(url="https://public.tableau.com" + BOOT, body=None):
    return {t.locator["sheet"]: t for t in tableau.tables(url, body if body is not None else reply())}


def test_data_replies_are_recognised_on_any_tableau_server():
    assert tableau.is_data_reply("https://public.tableau.com" + BOOT)
    assert tableau.is_data_reply("https://dash.example.gov.in/t/health" + BOOT)
    assert tableau.is_data_reply("https://public.tableau.com/vizql/w/Diag_WB/v/Dashboard/sessions/"
                                 "ABC-0:0/commands/tabdoc/notify-first-client-render")
    assert not tableau.is_data_reply("https://public.tableau.com/vizql/w/Diag_WB/v/Dashboard/"
                                     "startSession/viewing")
    assert not tableau.is_data_reply("https://example.org/api/bootstrap")


def test_each_chart_becomes_a_table_named_by_its_columns():
    tables = by_sheet()
    district = tables["4"]
    assert district.kind == "rendered_table"
    assert list(district.df.columns) == ["District", "No. of Test", "% of Total No. of Test"]
    assert district.df["District"].tolist() == DISTRICTS
    assert district.df["No. of Test"].tolist() == [396859, 1106130, 2317958]
    assert district.locator == {"source": "tableau", "host": "public.tableau.com",
                                "workbook": "Diag_WB", "view": "Dashboard", "sheet": "4"}
    assert district.title == "Tableau Dashboard · District, No. of Test, % of Total No. of Test"


def test_single_figures_are_one_table_and_captions_are_dropped():
    tables = by_sheet()
    figures = tables["(figures)"]
    assert figures.df.to_dict("records") == [{"No. of Test": 3820947, "Reporting Coverage": 0.988}]
    assert "11" not in tables  # "Trend" is a chart caption, not data


def test_missing_values_and_broken_sheets():
    broken = _sheet([("District", "District", "dimension", "cstring")], [[0, 99]])  # index out of range
    nulls = _sheet([("District", "District", "dimension", "cstring"),
                    ("SUM(Beds)", "Beds", "measure", "cstring")], [[0, 1], [4, 4]])
    tables = by_sheet(body=reply(**{"9": broken, "5": nulls}))
    assert "9" not in tables  # never a misaligned guess
    assert tables["5"].df["Beds"].isna().all()
    assert tableau.tables("https://public.tableau.com" + BOOT, b"not tableau") == []


def test_same_table_is_found_again_on_refresh():
    first, again = by_sheet()["4"], by_sheet()["4"]
    assert feeds.locator_matches(first.locator, again.locator)


@pytest.mark.browser
def test_search_reads_an_embedded_tableau_dashboard(db, httpserver, loopback_ok, browser_ok):
    helpers.serve(httpserver)
    httpserver.expect_request(BOOT, method="POST").respond_with_data(
        reply(), content_type="application/octet-stream;charset=UTF-8")
    httpserver.expect_request("/viz").respond_with_data(
        f"<html><body><canvas></canvas><script>fetch('{BOOT}', {{method: 'POST', body: 'sheet_id=Dashboard'}})"
        "</script></body></html>", content_type="text/html")
    httpserver.expect_request("/dash").respond_with_data(
        '<html><body><h1>Diagnostic</h1><iframe src="/viz"></iframe></body></html>',
        content_type="text/html")
    scan = helpers.run(db, httpserver.url_for("/dash"), loopback_ok, render="always")
    found = {f.locator.get("sheet"): f for f in db.query(ScrapeFinding).filter_by(scan_id=scan.id)
             if (f.locator or {}).get("source") == "tableau"}
    assert set(found) == {"4", "(figures)"}
    assert found["4"].rows == 3 and found["4"].column_names[0] == "District"
