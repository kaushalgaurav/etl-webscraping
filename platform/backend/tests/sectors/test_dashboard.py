"""The sector dashboard (spec §5.11): filters, view (cards, trend, ranking, map, parts), fixed-sentence
insights and the CSV export, built on the sample."""
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from tests.sectors.conftest import at, upload

SAMPLE = Path(__file__).with_name("fixtures") / "ihme_data.xlsx"
SECTOR = 7201


@pytest.fixture(scope="module")
def app_client():
    from app.main import app
    from app.modules.jobs import service as jobs
    from app.modules.sectors import pipeline

    patch = pytest.MonkeyPatch()
    patch.setattr(jobs._forecast_executor, "submit", lambda fn, *args: fn(*args))
    patch.setattr(pipeline, "today", lambda: date(2026, 12, 22))
    c = TestClient(app)
    status = upload(c, SECTOR, [("ihme_data.xlsx", SAMPLE.read_bytes())])
    assert status["status"] == "ready"
    yield c
    patch.undo()


@pytest.fixture(scope="module")
def filters(app_client):
    return app_client.get(f"{at(SECTOR)}/filters").json()


def _key(filters, name):
    return next(f["key"] for g in filters["figures"] for f in g["items"] if f["name"].startswith(name + " ·"))


@pytest.fixture(scope="module")
def bihar(app_client, filters):
    r = app_client.post(f"{at(SECTOR)}/view", json={"figure": _key(filters, "Maternal disorders"), "place": "Bihar",
                                                 "year": "2023"})
    assert r.status_code == 200, r.text
    return r.json()


def test_filters_group_figures_and_places(filters):
    [group] = filters["figures"]
    assert group["name"] == "Deaths (% of all deaths)" and len(group["items"]) == 12
    levels = {lv["level"]: len(lv["items"]) for lv in filters["places"]}
    assert levels == {"india": 1, "state": 29, "other": 2}
    assert filters["years"][0] == "2010" and filters["years"][-1] == "2023"
    assert filters["estimate_years"] == ["2024", "2025", "2026", "2027", "2028"]
    assert filters["default"] == {"figure": _key(filters, "Maternal disorders"), "place": "India", "year": "2023"}


def test_cards_show_the_value_its_range_change_rank_and_estimate(bihar):
    cards = {c["key"]: c for c in bihar["cards"]}
    assert cards["value"]["text"] == "0.390%" and cards["value"]["range"] is not None
    assert cards["previous"]["text"].startswith(("up", "down"))
    assert "of 29 states" in cards["rank"]["text"]
    assert cards["estimate"]["period"] == "2028" and "likely between" in cards["estimate"]["text"]


def test_panels_in_the_etl_chart_format(bihar):
    panels = {p["type"]: p for p in bihar["panels"]}
    assert set(panels) >= {"trend", "ranking", "map", "parts", "parts_heatmap"}
    trend = panels["trend"]
    assert trend["renderer"] == "apexcharts" and trend["option"]["chart"]["height"] == trend["height"]
    names = [s["name"] for s in trend["option"]["series"]]
    assert names[:1] == ["Actual"] and "Estimate" in names and "Likely low" in names
    shaded = trend["option"]["annotations"]["xaxis"]
    assert shaded[0]["x"] == "2020" and shaded[0]["x2"] == "2021"
    actual = next(s for s in trend["option"]["series"] if s["name"] == "Actual")["data"]
    assert actual[-6]["x"] == "2023" or any(p["x"] == "2023" and abs(p["y"] - 0.390) < 0.001 for p in actual)
    ranking = panels["ranking"]["option"]["series"][0]["data"]
    assert len(ranking) == 29 and any(p["x"] == "Bihar" and p.get("fillColor") for p in ranking)
    assert panels["map"]["renderer"] == "leaflet" and panels["map"]["map"]["name"] == "in-states"
    assert len(panels["parts"]["option"]["series"][0]["data"]) == 10
    assert panels["parts_heatmap"]["renderer"] == "apexcharts"


def test_insights_are_fixed_sentences_at_most_five(bihar):
    texts = [i["text"] for i in bihar["insights"]]
    assert 1 <= len(texts) <= 5
    assert not any("about the same" in t for t in texts)
    assert any(t.startswith("Maternal hemorrhage is 32% of Maternal disorders in Bihar") for t in texts)
    assert all(i["numbers"] for i in bihar["insights"])


def test_the_unusual_years_note_is_said(bihar):
    assert any("2020–2021 looked unusual" in n for n in bihar["notes"])


def test_a_figure_that_is_not_a_total_has_no_parts_panels(app_client, filters):
    r = app_client.post(f"{at(SECTOR)}/view", json={"figure": _key(filters, "Maternal hemorrhage"), "place": "India"})
    types = {p["type"] for p in r.json()["panels"]}
    assert "parts" not in types and "trend" in types


def test_unknown_choices_are_refused(app_client, filters):
    assert app_client.post(f"{at(SECTOR)}/view", json={"figure": "nope", "place": "India"}).status_code == 422
    k = _key(filters, "Maternal disorders")
    assert app_client.post(f"{at(SECTOR)}/view", json={"figure": k, "place": "Atlantis"}).status_code == 422
    assert app_client.post(f"{at(SECTOR)}/view", json={"figure": k, "place": "India", "year": "1999"}).status_code == 422


def test_export_has_every_value_and_estimate(app_client):
    r = app_client.get(f"{at(SECTOR)}/export.csv")
    assert r.status_code == 200 and r.content.startswith("\ufeff".encode())
    from io import StringIO

    df = pd.read_csv(StringIO(r.content.decode("utf-8-sig")))
    assert list(df.columns)[:5] == ["figure", "place", "level", "period", "kind"]
    assert (df["kind"] == "actual").sum() == 5376 and (df["kind"] == "estimate").sum() > 0


def test_a_sector_without_a_build_has_no_dashboard(app_client):
    app_client.put("/sectors/7299", json={"name": "Empty"})
    new = app_client.post("/sectors/7299/uploads", json={"files": [{"name": "a.csv", "size": 3}]}).json()["data_id"]
    assert app_client.get(f"/sectors/7299/data/{new}/filters").status_code == 409
    assert app_client.get("/sectors/7299").json()["data"] == []            # its file never came: not listed
