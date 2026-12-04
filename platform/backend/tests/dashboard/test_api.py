"""/dashboards endpoints on a real merged survey (two Website tables, Bihar)."""
from fastapi.testclient import TestClient

from app.main import app
from tests.web_warehouse.helpers import new_survey
from tests.web_warehouse.test_merge import merged, web

client = TestClient(app)


def _survey(db):
    s = new_survey()
    rows = [["Patna", "5"], ["Gaya", "3"], ["Nalanda", "4"], ["Muzaffarpur", "6"], ["Bhagalpur", "2"],
            ["Darbhanga", "7"]]
    t = web(db, s, rows)
    other = web(db, s, [[r[0], str(int(r[1]) * 2)] for r in rows], name="Clinics")
    merged(db, s, [], [t, other])
    return s


def test_view_200(db):
    s = _survey(db)
    resp = client.post(f"/dashboards/{s}/view", json={"filters": {}})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["scope"]["name"] == "Bihar"
    assert body["sections"]["explore"] and body["cards"]


def test_view_404_unmerged():
    assert client.post(f"/dashboards/{new_survey()}/view", json={}).status_code == 404


def test_view_422_bad_state(db):
    s = _survey(db)
    resp = client.post(f"/dashboards/{s}/view", json={"filters": {"state": "Atlantis"}})
    assert resp.status_code == 422 and "Atlantis" in resp.text


def test_panel_chart_switch(db):
    s = _survey(db)
    resp = client.post(f"/dashboards/{s}/panel", json={"key": "explore.share", "chart": "bars"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["key"] == "explore.share" and resp.json()["option"]["chart"]["type"] == "bar"
    assert client.post(f"/dashboards/{s}/panel", json={"key": "explore.ranking", "chart": "dot_plot"}).status_code == 422
    assert client.post(f"/dashboards/{s}/panel", json={"key": "explore.nothing"}).status_code == 422


def test_export_csv_has_bom(db):
    s = _survey(db)
    resp = client.get(f"/dashboards/{s}/export.csv")
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/csv")
    assert resp.content.startswith("﻿".encode("utf-8"))
    assert b"Patna" in resp.content


def test_map_geojson_in_states_has_features_and_cache_header():
    resp = client.get("/dashboards/maps/in-states.geojson")
    assert resp.status_code == 200
    body = resp.json()
    assert body["type"] == "FeatureCollection" and len(body["features"]) == 36
    assert "Bihar" in {f["properties"]["name"] for f in body["features"]}
    # Leaflet needs longitude/latitude (WGS84), rings closed.
    rings = [r for f in body["features"] for poly in f["geometry"]["coordinates"] for r in poly]
    assert all(67 < lon < 98 and 6 < lat < 38 for r in rings for lon, lat in r)
    assert all(r[0] == r[-1] for r in rings)
    assert len(resp.content) < 1_500_000
    bihar = client.get("/dashboards/maps/in-10-districts.geojson").json()
    assert {"Patna", "Gaya"} <= {f["properties"]["name"] for f in bihar["features"]}
    assert "max-age=86400" in resp.headers["cache-control"]
    again = client.get("/dashboards/maps/in-states.geojson", headers={"If-None-Match": resp.headers["etag"]})
    assert again.status_code == 304
    assert client.get("/dashboards/maps/in-10-districts.geojson").status_code == 200
    assert client.get("/dashboards/maps/mars.geojson").status_code == 404


def test_figures_lists_how(db):
    s = _survey(db)
    resp = client.get(f"/dashboards/{s}/figures")
    assert resp.status_code == 200
    fig = resp.json()[0]
    assert set(fig["how"]) == {"label", "direction", "theme", "kind"}
    assert fig["key"].startswith(("web:", "rate:")) or fig["key"] == fig["id"]
