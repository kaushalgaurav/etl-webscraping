"""Report HTML to PDF in a headless Chromium that can reach nothing but our page.

Its own browser, not the Website tab's: that one goes through the address guard
because it visits outside sites; this one loads only `render.BASE` (the page,
`report.js`, `assets/`, `designs/<key>/`), served from memory and disk by
request interception. Every other request is aborted and recorded in `blocked`.
One report browser at a time across jobs (`_LOCK`), to keep memory in check.
"""
from __future__ import annotations

import re
import threading
from typing import Callable

from app.core.config import settings
from app.modules.dashboard_report import designs
from app.modules.dashboard_report.render import BASE

INSTALL = "python -m playwright install --with-deps chromium"
_LOCK = threading.Lock()
CONTENT_WIDTH_PX = 672   # (210 - 2 x 16) mm at 96 px per inch
_TYPES = {"html": "text/html; charset=utf-8", "js": "application/javascript", "css": "text/css",
          "svg": "image/svg+xml", "woff2": "font/woff2", "ttf": "font/ttf", "png": "image/png", "jpg": "image/jpeg",
          "txt": "text/plain"}


class BrowserUnavailable(RuntimeError):
    def __init__(self, detail: str = ""):
        super().__init__("Reports need the headless browser (Chromium). Install it with: " + INSTALL
                         + (f" ({detail})" if detail else ""))


class PrintError(RuntimeError):
    """The page could not be printed (charts never finished, browser crash...)."""


def page_count(data: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", data))


def _local_file(path: str) -> tuple[bytes, str] | None:
    """A file the report page may load: report.js, assets/<name>, designs/<key>/<file>."""
    parts = path.split("/")
    if parts == ["report.js"]:
        file = designs.TEMPLATES_DIR / "report.js"
    elif len(parts) == 2 and parts[0] == "assets" and parts[1] in designs.asset_names():
        file = designs.ASSETS_DIR / parts[1]
    elif len(parts) == 3 and parts[0] == "designs" and parts[1] in designs.DESIGNS and "/" not in parts[2]:
        file = designs.TEMPLATES_DIR / "designs" / parts[1] / parts[2]
    else:
        return None
    if not file.is_file():
        return None
    return file.read_bytes(), _TYPES.get(file.suffix.lstrip("."), "application/octet-stream")


# Requests the page makes all go to report.invalid and are answered by route(). Anything
# route() can't see (WebSockets, prefetch, DNS) must still go nowhere: every connection is
# sent to a closed local port, loopback included, and host names don't resolve.
_OFFLINE = {"proxy": {"server": "http://127.0.0.1:9", "bypass": "<-loopback>"},
            "args": ["--host-resolver-rules=MAP * ~NOTFOUND", "--proxy-bypass-list=<-loopback>"]}


class Printer:
    def __init__(self, on_wait: Callable[[str], None] | None = None):
        self.on_wait = on_wait
        self.blocked: list[str] = []
        self.errors = 0
        self._pw = self._browser = None
        self._locked = False

    def __enter__(self) -> "Printer":
        if not settings.scrape_browser_enabled:
            raise BrowserUnavailable("browser mode is turned off: PLATFORM_SCRAPE_BROWSER_ENABLED")
        if not _LOCK.acquire(blocking=False):
            if self.on_wait:
                self.on_wait("Waiting for another report to finish printing")
            _LOCK.acquire()
        self._locked = True
        try:
            from playwright.sync_api import sync_playwright

            self._pw = sync_playwright().start()
            self._launch()
        except Exception as exc:  # noqa: BLE001 - missing package, missing Chromium, sandbox...
            self.__exit__(None, None, None)
            raise BrowserUnavailable(str(exc).splitlines()[0][:200]) from exc
        return self

    def _launch(self) -> None:
        self._browser = self._pw.chromium.launch(
            headless=True, chromium_sandbox=settings.scrape_browser_sandbox,
            proxy=_OFFLINE["proxy"], args=_OFFLINE["args"])

    def __exit__(self, *exc) -> None:
        for closing in (self._browser, self._pw):
            if closing is None:
                continue
            try:
                closing.close() if closing is self._browser else closing.stop()
            except Exception:  # noqa: BLE001 - a dead browser; carry on cleaning up
                pass
        self._browser = self._pw = None
        if self._locked:
            self._locked = False
            _LOCK.release()

    def _ensure_browser(self) -> None:
        """A browser the watchdog killed is replaced, so the next place still prints."""
        if self._browser is None or not self._browser.is_connected():
            try:
                if self._browser is not None:
                    self._browser.close()
            except Exception:  # noqa: BLE001
                pass
            self._launch()

    def pdf(self, html: str, timeout_s: float = 60) -> bytes:
        self._ensure_browser()
        from app.modules.scraping.discover_browser import _browser_pid

        # Watchdog: a page that hangs Chrome (or a pdf() that never returns) is cut off by
        # killing the browser, so the lock and the job always move on.
        pid = _browser_pid(self._browser)
        watchdog = threading.Timer(2 * timeout_s + 30, _kill, args=(pid,))
        watchdog.daemon = True
        watchdog.start()
        # The window is as wide as the printable area (A4 minus the 16 mm side margins
        # in report.html), so charts measure the width they will print at; a wider
        # chart would make Chrome shrink every page to fit it.
        page = None
        try:
            page = self._browser.new_page(viewport={"width": CONTENT_WIDTH_PX, "height": 1123})

            def handle(route) -> None:
                url = route.request.url
                if url == BASE:
                    route.fulfill(status=200, body=html.encode("utf-8"), content_type=_TYPES["html"])
                    return
                found = _local_file(url[len(BASE):].split("?")[0]) if url.startswith(BASE) else None
                if found is None:
                    self.blocked.append(url)
                    route.abort()
                    return
                body, kind = found
                route.fulfill(status=200, body=body, content_type=kind)

            def refuse_socket(ws) -> None:
                # Never connect_to_server(): the socket stays a dead end. (Calling ws.close()
                # here deadlocks Playwright's sync API.)
                self.blocked.append(ws.url)

            page.route("**/*", handle)
            page.route_web_socket("**/*", refuse_socket)
            try:
                page.goto(BASE, wait_until="load", timeout=timeout_s * 1000)
                page.wait_for_function("window.reportReady === true", timeout=timeout_s * 1000)
            except Exception as exc:  # noqa: BLE001 - Playwright's TimeoutError, killed browser
                raise PrintError("Charts did not finish drawing") from exc
            try:
                self.errors += int(page.evaluate("window.reportErrors || 0"))
                return page.pdf(format="A4", print_background=True, prefer_css_page_size=True)
            except Exception as exc:  # noqa: BLE001
                raise PrintError(f"The page could not be printed: {str(exc).splitlines()[0][:200]}") from exc
        finally:
            watchdog.cancel()
            if page is not None:
                try:
                    page.close()
                except Exception:  # noqa: BLE001 - the browser may be gone
                    pass


def _kill(pid: int | None) -> None:
    if pid:
        import os
        import signal

        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
