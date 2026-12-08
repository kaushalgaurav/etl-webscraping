from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.local_ui import mount_local_ui


def _client(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("LOCAL_UI", raising=False)
    else:
        monkeypatch.setenv("LOCAL_UI", value)
    app = FastAPI(root_path="/etl")  # same as app/main.py (deployed behind a proxy under /etl)
    mounted = mount_local_ui(app)
    return mounted, TestClient(app)


def test_ui_is_off_by_default(monkeypatch):
    mounted, client = _client(monkeypatch, None)
    assert mounted is False
    assert client.get("/ui/").status_code == 404


def test_ui_serves_page_and_assets_when_on(monkeypatch):
    mounted, client = _client(monkeypatch, "1")
    assert mounted is True
    page = client.get("/ui/")
    assert page.status_code == 200
    assert "<title>Nimbli data platform</title>" in page.text
    assert client.get("/ui/app.js").status_code == 200
    assert client.get("/ui/style.css").status_code == 200


def test_ui_without_slash_redirects(monkeypatch):
    _, client = _client(monkeypatch, "true")
    r = client.get("/ui", follow_redirects=False)
    assert r.status_code in (301, 302, 307)
    assert r.headers["location"].endswith("ui/")


def test_ui_refuses_paths_outside_its_folder(monkeypatch):
    _, client = _client(monkeypatch, "1")
    assert client.get("/ui/missing.js").status_code == 404
    assert client.get("/ui/..%2Flocal_ui.py").status_code == 404


def test_ui_has_refresh_and_assistant_screens(monkeypatch):
    _, client = _client(monkeypatch, "1")
    page = client.get("/ui/").text
    for href in ("#/refresh", "#/assistant"):
        assert f'href="{href}"' in page
    assert "#/notifications" not in page
    assert 'id="user-input"' in page and 'id="partner-input"' not in page
    js = client.get("/ui/app.js").text
    for name in ("pages.refresh", "pages.assistant"):
        assert name in js
    assert "pages.notifications" not in js


def test_ui_has_live_feed_save_preview(monkeypatch):
    _, client = _client(monkeypatch, "1")
    js = client.get("/ui/app.js").text
    assert "signals.live" in js.replace("(t.signals || {}).live", "signals.live")
    assert "/warehouse/web/state-values" in js and "indicators" in js


def test_ui_quiets_non_place_feeds_and_shows_samples(monkeypatch):
    _, client = _client(monkeypatch, "1")
    js = client.get("/ui/app.js").text
    assert "Other data feeds (no places found)" in js and "live.sample" in js


def test_ui_has_rename_page_names_and_one_clock(monkeypatch):
    _, client = _client(monkeypatch, "1")
    js = client.get("/ui/app.js").text
    assert "data-rename" in js and "/warehouse/web/tables/" in js  # Rename a Website table
    assert "suggested_name" in js and "nameSource" in js           # names from the page
    assert 'timeZone: "Asia/Kolkata"' in js                       # every time in IST


def test_save_button_cannot_send_twice(monkeypatch):
    _, client = _client(monkeypatch, "1")
    js = client.get("/ui/app.js").text
    assert 'saveBtn.disabled = true' in js  # a Save takes ~30 s; a second click sent it again (409)


def test_ui_dashboard_draws_the_dynamic_dashboard(monkeypatch):
    _, client = _client(monkeypatch, "1")
    js = client.get("/ui/app.js").text
    for call in ("/dashboards/${D.sid}/filters", "/dashboards/${D.sid}/view", "/dashboards/${D.sid}/panel",
                 "/dashboards/${D.sid}/config", "/dashboards/${D.sid}/figures", "/dashboards/maps/"):
        assert call in js
    assert "apexcharts@3.54.1" in js and "leaflet@1.9.4" in js       # the versions the options are written for
    assert "dismiss_key" in js and "based_on_version" in js           # Hide and Configure save like the portal
    assert "/dashboard-report/summary" not in js                       # the old fixed cards page is gone
    assert "/dashboard-report/designs" in js and "/dashboard-report/reports" in js
