"""Printing report HTML to PDF in an offline headless Chrome."""
import time

import pytest

from app.core.config import settings
from app.modules.dashboard import service
from app.modules.dashboard.scope import Filters
from app.modules.dashboard_report import printer, render
from tests.dashboard import helpers as h


@pytest.fixture
def ctx(monkeypatch):
    box = {"ctx": h.context()}
    monkeypatch.setattr(service, "get_context", lambda db, sid: box["ctx"])
    return box


@pytest.mark.browser
def test_prints_a_real_pdf_offline(db, ctx, browser_ok):
    v = service.view(db, 1, Filters(state="Bihar"))
    with printer.Printer() as p:
        data = p.pdf(render.html(v, design="blocks", survey_name="S", maps=render.maps_for(v)))
        assert p.blocked == []
        assert p.errors == 0
    assert data.startswith(b"%PDF") and printer.page_count(data) >= 4


@pytest.mark.browser
def test_outside_request_is_blocked(browser_ok):
    page = ('<html><body><img src="https://example.com/x.png">'
            '<script>window.reportReady = true</script></body></html>')
    with printer.Printer() as p:
        p.pdf(page)
        assert any("example.com" in u for u in p.blocked)


@pytest.mark.browser
def test_broken_chart_still_prints(db, ctx, browser_ok):
    v = service.view(db, 1, Filters(state="Bihar"))
    panel = next(p for p in v["sections"]["explore"]
                 if p["renderer"] == "apexcharts" and p["type"] in render.EVIDENCE_TYPES)
    panel["option"] = {"chart": {"type": "no-such-chart"}, "series": "broken"}
    t0 = time.monotonic()
    with printer.Printer() as p:
        data = p.pdf(render.html(v, design="blocks", survey_name="S", maps=render.maps_for(v)))
        assert p.errors >= 1
    assert data.startswith(b"%PDF") and time.monotonic() - t0 < 30


def test_browser_off_is_unavailable(monkeypatch):
    monkeypatch.setattr(settings, "scrape_browser_enabled", False)
    with pytest.raises(printer.BrowserUnavailable, match="playwright install --with-deps chromium"):
        with printer.Printer():
            pass


def test_page_count():
    assert printer.page_count(b"<< /Type /Pages >> << /Type /Page >> << /Type /Page>>") == 2


@pytest.mark.browser
def test_pages_are_not_shrunk_to_fit_wide_charts(db, ctx, browser_ok):
    """The cover's background must fill the whole A4 page (Chrome shrinks every page
    when a chart is drawn wider than the printable area)."""
    import io

    import pdfplumber

    v = service.view(db, 1, Filters(state="Bihar"))
    with printer.Printer() as p:
        data = p.pdf(render.html(v, design="blocks", survey_name="S", maps=render.maps_for(v)))
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        cover = pdf.pages[0]
        assert any(r["width"] > cover.width - 2 and r["height"] > cover.height - 2 for r in cover.rects)


@pytest.mark.browser
def test_websocket_is_refused(browser_ok):
    """route() doesn't see WebSockets: the browser itself must refuse them."""
    import socket
    import threading

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    server.settimeout(4)
    port = server.getsockname()[1]
    got = []

    def accept():
        try:
            conn, _ = server.accept()
            got.append(conn.recv(200))
            conn.close()
        except OSError:
            pass

    t = threading.Thread(target=accept)
    t.start()
    page = (f'<html><body><script>try {{ new WebSocket("ws://127.0.0.1:{port}/x") }} catch (e) {{}}'
            'setTimeout(() => window.reportReady = true, 1500)</script></body></html>')
    with printer.Printer() as p:
        p.pdf(page)
    t.join()
    server.close()
    assert got == []


@pytest.mark.browser
def test_a_hung_page_is_cut_off_and_the_next_place_still_prints(browser_ok):
    hung = "<html><body><script>while (true) {}</script></body></html>"
    ok = "<html><body><p>fine</p><script>window.reportReady = true</script></body></html>"
    t0 = time.monotonic()
    with printer.Printer() as p:
        with pytest.raises(printer.PrintError):
            p.pdf(hung, timeout_s=3)
        assert time.monotonic() - t0 < 20
        assert p.pdf(ok).startswith(b"%PDF")
