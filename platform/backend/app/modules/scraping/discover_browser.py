"""Open a JavaScript page in a headless Chromium (spec §4.3).

Used when the plain read (discover_http) found an empty JavaScript shell or
no tables, when the plain read was refused (firewall, 403, a CAPTCHA with no
data), or when the admin asked for it. Returns the rendered HTML,
which the scan reads with the same parse_page as a plain page, plus:
  - feeds: JSON the page fetched by itself while loading (its data API),
  - downloads: files produced by up to 3 Export / Download buttons,
  - tabs: what each tab of a tab strip shows once clicked (`_open_tabs`):
    dashboards often load a tab's data only when it is clicked. Its feeds are
    labelled with the tab's name; HTML that holds tables is kept per tab.
A report-filter form (GET, drop-downs only, nothing to type) on a page with
no data yet is submitted once with its default choices.

Safety (spec §9): every connection Chromium makes goes through a
FilteringProxy on 127.0.0.1, which applies the same address policy as the
plain path, so the browser can't reach private addresses. Loopback is not
exempt (`<-loopback>`). A fresh browser and context per call, no profile,
service workers blocked, the scraper's User-Agent (a desktop Chrome), Chromium's sandbox
on unless the server can't run it. One browser at a time (BROWSER_LOCK).

Time (spec §4.8): every Playwright wait takes its timeout from the render
budget and never 0, which Playwright reads as "no limit". Some calls take
no timeout at all (a script stuck in a loop blocks page.evaluate; a feed or
download that never ends blocks response.body / download.path), so a
watchdog thread closes the proxy and kills Chromium once the budget plus a
grace period has passed. One page can therefore never hold a job worker or
the browser lock.
"""
import json
import logging
import os
import re
import signal
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from app.core.config import settings
from app.modules.live_feeds.template import RecordedCall, safe_headers, secret_headers
from app.modules.scraping.browser_proxy import FilteringProxy
from app.modules.scraping.fetcher import Deadline, Fetched
from app.modules.scraping.files import FILE_EXTS
from app.modules.scraping import powerbi, tableau
from app.modules.scraping.safety import AddressPolicy, ScrapeBlocked, message

MB = 1_048_576
BROWSER_LOCK = threading.Lock()
log = logging.getLogger(__name__)

# JSON from these is tracking, not data: analytics domains (and their
# subdomains), and beacon endpoints named by their last path segment.
NOISE_DOMAINS = ("google-analytics.com", "googletagmanager.com", "doubleclick.net",
                 "facebook.com", "facebook.net", "hotjar.com", "hotjar.io", "clarity.ms",
                 "sentry.io", "newrelic.com", "nr-data.net", "segment.io", "segment.com",
                 "mixpanel.com", "amplitude.com", "cloudflareinsights.com")
NOISE_LAST_SEGMENTS = {"collect", "beacon", "track"}
EXPORT_PATTERN = r"\b(export|download|excel|csv)\b"
MAX_EXPORT_CLICKS = 3
QUIET_MS = 10_000
SCROLLS = 3
MAX_TAB_CLICKS = 15
TAB_QUIET_MS = 8_000  # longest wait for one tab's data
TAB_SCROLL_QUIET_MS = 3_000  # after each scroll inside a tab (charts that load when seen)
TAB_SCROLLS = 2
TAB_RESERVE_MS = 20_000  # never start a tab with less left: reading and exports come after
QUIET_GAP_SECONDS = 1.0  # no request for this long = the page has what it asked for
# Labels never clicked as tabs, even inside a tab strip.
TAB_SKIP = (r"^\s*(log\s*-?\s*(out|in|off)|sign\s*-?\s*(out|in|up|off)|delete|remove|"
            r"print|export|download|share|close|cancel|reset|clear)\b")
LAUNCH_MS = 30_000
WATCHDOG_GRACE_SECONDS = 5

# One pass in the page: the indexes of up to `max` visible buttons/links whose
# text says export/download, skipping plain links to data files.
_FIND_EXPORTS = """([pattern, exts, max]) => {
  const re = new RegExp(pattern, "i");
  const found = [];
  const all = document.querySelectorAll("button, a, [role=button]");
  for (let i = 0; i < all.length && found.length < max; i++) {
    const el = all[i];
    if (!el.getClientRects().length) continue;
    const text = (el.innerText || "").trim();
    if (!text || text.length > 60 || !re.test(text)) continue;
    const href = el.getAttribute("href");
    if (href) {
      let path = "";
      try { path = new URL(href, location.href).pathname.toLowerCase(); } catch (e) {}
      if (exts.some(x => path.endsWith(x))) continue;
    }
    found.push(i);
  }
  return found;
}"""


@dataclass
class Feed:
    url: str
    method: str
    payload: object
    size: int = 0  # bytes of the body, counted against the scan's total
    request_body: str | None = None
    request_headers: dict = field(default_factory=dict)  # live_feeds.template.safe_headers()
    tab: str | None = None  # the tab whose click loaded it; None = the page as it opened


@dataclass
class DashboardReply:
    """A data reply of an embedded Tableau or Power BI dashboard (not plain JSON)."""
    url: str
    request_body: str | None
    body: bytes


@dataclass
class TabView:
    """A tab as shown after clicking it, kept only when its HTML holds a table."""
    label: str
    html: str


@dataclass
class Rendered:
    final_url: str
    html: str
    feeds: list[Feed] = field(default_factory=list)
    downloads: list[Fetched] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    # Every xhr/fetch call the page made (for learning feed templates and token
    # steps). Holds real authorization values in memory only; never stored.
    calls: list[RecordedCall] = field(default_factory=list)
    tabs: list[TabView] = field(default_factory=list)
    # Embedded Tableau / Power BI dashboards' data replies, decoded by
    # scraping.tableau and scraping.powerbi.
    dashboards: list[DashboardReply] = field(default_factory=list)
    over_budget: bool = False


def _noop(_message: str) -> None:
    pass


def _is_noise(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if any(host == d or host.endswith("." + d) for d in NOISE_DOMAINS):
        return True
    segments = [s for s in parts.path.lower().split("/") if s]
    return bool(segments) and (segments[-1] in NOISE_LAST_SEGMENTS or "recaptcha" in segments)


def _looks_like_feed(response) -> bool:
    if response.request.resource_type not in ("xhr", "fetch") or response.status != 200:
        return False
    ctype = (response.headers.get("content-type") or "").lower()
    is_json = "json" in ctype or urlsplit(response.url).path.lower().endswith(".json")
    # Tableau's and Power BI's own JSON is their viewers' layout and settings;
    # their data is read by _DashboardReader.
    return (is_json and not _is_noise(response.url) and not tableau.is_tableau_url(response.url)
            and not powerbi.is_powerbi_url(response.url))


def _is_dashboard_data(response) -> bool:
    return (response.status == 200 and response.request.method == "POST"
            and (tableau.is_data_reply(response.url) or powerbi.is_data_reply(response.url)))


class _Clock:
    """Milliseconds left of the render budget, for Playwright timeouts."""

    def __init__(self, deadline: Deadline):
        self._end = time.monotonic() + min(settings.scrape_browser_seconds, deadline.remaining())

    def ms(self, cap: float | None = None) -> float:
        """Never 0: Playwright reads a timeout of 0 as "wait forever"."""
        left = max(1.0, (self._end - time.monotonic()) * 1000)
        return min(left, cap) if cap is not None else left

    def seconds(self) -> float:
        return max(0.0, self._end - time.monotonic())


class _Watchdog:
    """Ends a render that a call without a timeout has stuck: closes the
    proxy (unblocks streaming bodies and downloads) and kills Chromium
    (unblocks a page stuck in its own script)."""

    def __init__(self, seconds: float, proxy: FilteringProxy):
        self.fired = False
        self._pid: int | None = None
        self._proxy = proxy
        self._timer = threading.Timer(seconds, self._fire)
        self._timer.daemon = True

    def start(self, pid: int | None) -> None:
        self._pid = pid
        self._timer.start()

    def cancel(self) -> None:
        self._timer.cancel()

    def _fire(self) -> None:
        self.fired = True
        self._proxy.close()
        if self._pid:
            try:
                os.kill(self._pid, signal.SIGKILL)
            except OSError:
                pass


def _browser_pid(browser) -> int | None:
    try:
        info = browser.new_browser_cdp_session().send("SystemInfo.getProcessInfo")
    except Exception:
        return None
    return next((p["id"] for p in info.get("processInfo", []) if p.get("type") == "browser"), None)


def render(url: str, *, policy: AddressPolicy, deadline: Deadline,
           say: Callable[[str], None] = _noop, click_exports: bool = True) -> Rendered:
    if deadline.expired():
        raise ScrapeBlocked("timeout", message("timeout", n=settings.scrape_scan_seconds), url)
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise ScrapeBlocked("browser_unavailable", message("browser_unavailable"), url) from exc

    if not BROWSER_LOCK.acquire(timeout=max(0.0, deadline.remaining())):
        raise ScrapeBlocked("browser_failed", message("browser_failed"), url)
    try:
        if deadline.expired():
            raise ScrapeBlocked("timeout", message("timeout", n=settings.scrape_scan_seconds), url)
        with FilteringProxy(policy, settings.scrape_browser_mb * MB) as proxy:
            clock = _Clock(deadline)
            watchdog = _Watchdog(clock.seconds() + WATCHDOG_GRACE_SECONDS, proxy)
            try:
                with sync_playwright() as pw:
                    try:
                        browser = pw.chromium.launch(
                            headless=True,
                            timeout=clock.ms(LAUNCH_MS),
                            chromium_sandbox=settings.scrape_browser_sandbox,
                            proxy={"server": proxy.url},
                            args=["--proxy-bypass-list=<-loopback>",
                                  "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])
                    except PlaywrightError as exc:
                        raise ScrapeBlocked("browser_unavailable",
                                            message("browser_unavailable"), url) from exc
                    watchdog.start(_browser_pid(browser))
                    try:
                        rendered = _render_page(browser, url, clock, proxy, say, click_exports)
                    finally:
                        watchdog.cancel()
                        try:
                            browser.close()
                        except PlaywrightError:
                            pass  # already killed by the watchdog
            except PlaywrightError as exc:
                if watchdog.fired:
                    raise ScrapeBlocked("slow_response", message(
                        "slow_response", n=settings.scrape_browser_seconds), url) from exc
                raise ScrapeBlocked("browser_failed", message("browser_failed"), url) from exc
            rendered.refused = list(proxy.refused)
            rendered.over_budget = proxy.over_budget
            return rendered
    finally:
        BROWSER_LOCK.release()


def _render_page(browser, url: str, clock: _Clock, proxy: FilteringProxy,
                 say: Callable[[str], None], click_exports: bool) -> Rendered:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    context = browser.new_context(user_agent=settings.scrape_user_agent,
                                  accept_downloads=True, service_workers="block")
    try:
        page = context.new_page()
        responses = []
        page.on("response", lambda r: responses.append(r)
                if len(responses) < settings.scrape_feed_max and _looks_like_feed(r) else None)
        dashboard_raw = []
        page.on("response", lambda r: dashboard_raw.append(r)
                if len(dashboard_raw) < settings.scrape_feed_max and _is_dashboard_data(r) else None)
        calls_raw = []
        page.on("response", lambda r: calls_raw.append(r)
                if len(calls_raw) < 2 * settings.scrape_feed_max
                and r.request.resource_type in ("xhr", "fetch") else None)
        inflight = _Inflight(page)
        say("Opening the page in a browser")
        host = urlsplit(url).hostname or ""
        refused = ScrapeBlocked("private_address", message("private_address"), host)
        try:
            page.goto(url, wait_until="load", timeout=clock.ms())
        except PlaywrightTimeout:
            pass  # read whatever has loaded so far
        except PlaywrightError as exc:
            if host in proxy.refused:
                raise refused from exc
            raise
        # A refused plain-HTTP page arrives as the proxy's empty 403 answer,
        # not as an error, so ask the proxy.
        if host in proxy.refused or (urlsplit(page.url).hostname or "") in proxy.refused:
            raise refused
        try:
            page.wait_for_load_state("networkidle", timeout=clock.ms(QUIET_MS))
        except PlaywrightTimeout:
            pass  # a page that keeps polling never goes quiet
        for _ in range(SCROLLS):
            if clock.ms() <= 1000:
                break
            page.evaluate("window.scrollTo(0, document.body ? document.body.scrollHeight : 0)")
            page.wait_for_timeout(1000)
        _submit_form(page, clock, say)
        html = page.content()
        final_url = page.url
        # Bodies are read as soon as each view has loaded: a later click may
        # replace the page, and then they can no longer be read.
        reader, dashboard_reader = _FeedReader(), _DashboardReader()
        reader.read(responses)
        dashboard_reader.read(dashboard_raw)
        calls = _record_calls(calls_raw)
        downloads = _click_exports(page, clock) if click_exports else []
        tabs: list[TabView] = []
        if not _left_page(page, final_url):  # an export click may have moved us on
            reader.read(responses)
            dashboard_reader.read(dashboard_raw)
            calls += _record_calls(calls_raw[len(calls):])
            tabs = _open_tabs(page, final_url, clock, say, inflight, responses, calls_raw,
                              reader, calls)
            dashboard_reader.read(dashboard_raw)
        return Rendered(final_url=final_url, html=html, feeds=reader.feeds, downloads=downloads,
                        calls=calls, tabs=tabs, dashboards=dashboard_reader.replies)
    finally:
        try:
            context.close()
        except PlaywrightError:
            pass  # the watchdog killed the browser; what was read is kept


_SUBMIT = "input[type=submit], button[type=submit], button:not([type])"
# The first *report filter* form on a page with no data table yet; -1 when there
# is none. A report filter only reads: it is sent with GET, chooses with
# drop-downs, and needs nothing typed. So never a login (password), an upload,
# a message box, a CAPTCHA, a POST form (feedback, grievance, subscribe), or a
# search box left empty.
_FIND_FORM = """(submit) => {
  if (document.querySelector('table tr td')) return -1;
  const typed = 'input:not([type]), input[type=text], input[type=search], input[type=email], ' +
                'input[type=tel], input[type=number]';
  const isReportFilter = f => {
    if ((f.getAttribute('method') || 'get').toLowerCase() !== 'get') return false;
    if (!f.querySelector('select') || !f.querySelector(submit)) return false;
    if (f.querySelector('input[type=password], input[type=file], textarea')) return false;
    if (/captcha/i.test(f.innerHTML)) return false;
    return [...f.querySelectorAll(typed)].every(i => i.value.trim() !== '');
  };
  return [...document.forms].findIndex(isReportFilter);
}"""


def _submit_form(page, clock: _Clock, say: Callable[[str], None]) -> None:
    """A report page that shows data only after "choose options, press Show":
    press it once with the options as they are (usually "All" / the latest)."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    if clock.ms() <= 3000:
        return
    try:
        index = page.evaluate(_FIND_FORM, _SUBMIT)
        if index < 0:
            return
        say("Submitting the page's form with its default choices")
        page.locator("form").nth(index).locator(_SUBMIT).first.click(timeout=clock.ms(3000))
        try:
            page.wait_for_load_state("networkidle", timeout=clock.ms(QUIET_MS))
        except PlaywrightTimeout:
            pass
    except Exception:
        log.debug("Form submit failed", exc_info=True)  # the page as it was is still read


def _request_headers(request) -> dict:
    try:
        return request.all_headers()
    except Exception:
        return dict(request.headers or {})


def _record_calls(responses) -> list[RecordedCall]:
    calls = []
    for response in responses:
        request = response.request
        headers = _request_headers(request)
        try:
            head = response.text()[:4096]
        except Exception:
            head = ""
        calls.append(RecordedCall(
            url=response.url, method=request.method, body=request.post_data,
            status=response.status, headers=safe_headers(headers), text_head=head,
            real_auth=next((v for k, v in headers.items() if k.lower() == "authorization"), None),
            secrets=secret_headers(headers)))
    return calls


class _FeedReader:
    """Reads the feed responses that arrived since its last read. All feed
    bodies held at once stay within the scan's total; a request already read
    (same method, address and body, e.g. asked again by a later tab) is kept once."""

    def __init__(self):
        self.feeds: list[Feed] = []
        self.upto = 0
        self._total = 0
        self._seen: set[tuple] = set()

    def read(self, responses: list, tab: str | None = None) -> None:
        cap = settings.scrape_feed_mb * MB
        new, self.upto = responses[self.upto:], len(responses)
        for response in new:
            key = (response.request.method, response.url, response.request.post_data)
            if key in self._seen:
                continue
            declared = response.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > cap:
                continue
            try:
                body = response.body()
            except Exception:
                continue  # evicted or failed; nothing to read
            if len(body) > cap or self._total + len(body) > settings.scrape_total_mb * MB:
                continue
            try:
                payload = json.loads(body.decode("utf-8-sig"))
            except (UnicodeDecodeError, ValueError):
                continue
            self._total += len(body)
            self._seen.add(key)
            self.feeds.append(Feed(url=response.url, method=response.request.method,
                                   payload=payload, size=len(body),
                                   request_body=response.request.post_data,
                                   request_headers=safe_headers(_request_headers(response.request)),
                                   tab=tab))


class _DashboardReader:
    """Keeps the bodies of Tableau / Power BI data replies (an embedded
    dashboard's data), read as soon as each view has loaded, within the feed
    size limits."""

    def __init__(self):
        self.replies: list[DashboardReply] = []
        self.upto = 0
        self._total = 0

    def read(self, responses: list) -> None:
        new, self.upto = responses[self.upto:], len(responses)
        for response in new:
            try:
                body = response.body()
            except Exception:
                continue
            if len(body) > settings.scrape_feed_mb * MB or \
                    self._total + len(body) > settings.scrape_total_mb * MB:
                continue
            self._total += len(body)
            self.replies.append(DashboardReply(response.url, response.request.post_data, body))


class _Inflight:
    """Requests the page has asked for and not yet got, to tell when a click's
    data has arrived (Playwright's "networkidle" only covers the first load)."""
    KINDS = ("xhr", "fetch", "script", "document")

    def __init__(self, page):
        self.pending: set = set()
        self.last = time.monotonic()
        page.on("request", self._start)
        page.on("requestfinished", self._end)
        page.on("requestfailed", self._end)

    def _start(self, request) -> None:
        if request.resource_type in self.KINDS:
            self.pending.add(request)
            self.last = time.monotonic()

    def _end(self, request) -> None:
        if request in self.pending:
            self.pending.discard(request)
            self.last = time.monotonic()

    def touch(self) -> None:
        self.last = time.monotonic()


def _wait_quiet(page, inflight: _Inflight, clock: _Clock, cap_ms: float) -> None:
    """Until nothing is pending and nothing started for QUIET_GAP_SECONDS, at most
    `cap_ms` (a page that keeps polling never goes quiet)."""
    end = time.monotonic() + clock.ms(cap_ms) / 1000
    while time.monotonic() < end:
        page.wait_for_timeout(250)  # also lets the page's events reach us
        if not inflight.pending and time.monotonic() - inflight.last >= QUIET_GAP_SECONDS:
            return


# The tab strips on the page, by markup only: a tab is a short, visible,
# clickable label that says it is a tab (role="tab", a Bootstrap tab/pill
# toggle, or a "tab" class name on it or a near parent: nav-tabs, mat-tab,
# p-tabmenuitem, ant-tabs-tab, MuiTab... but not "table" or a tab's content
# panel) and sits in a strip (list, nav, tablist, menubar, or "tab"-classed box)
# with at least one other tab. Nothing in a table cell, nothing that opens a
# new window or another site, no log out / delete / print. Per strip, the tab
# already showing (aria-selected, aria-current, an active/selected/highlight
# class; else the first) is left alone. Returns [{id, label}] in page order and
# marks each with data-scan-tab="<id>".
_FIND_TABS = """([max, skip]) => {
  const skipRe = new RegExp(skip, "i");
  document.querySelectorAll("[data-scan-tab]").forEach(e => e.removeAttribute("data-scan-tab"));
  const tabToken = c => /tab(?!l)/i.test(c) && !/tabul|tab-?(pane|panel|content|body|container)/i.test(c);
  const tabClass = n => [...(n.classList || [])].some(tabToken);
  const label = el => (el.innerText || "").trim().replace(/\\s+/g, " ");
  const opensElsewhere = el => {
    const a = el.closest("a");
    if (!a) return false;
    if ((a.getAttribute("target") || "").toLowerCase() === "_blank") return true;
    const href = (a.getAttribute("href") || "").trim();
    if (!href || href.startsWith("#") || href.toLowerCase().startsWith("javascript:")) return false;
    try { return new URL(href, location.href).origin !== location.origin; } catch (e) { return true; }
  };
  const looksLikeTab = el => {
    if (el.getAttribute("role") === "tab") return true;
    const toggle = el.getAttribute("data-bs-toggle") || el.getAttribute("data-toggle");
    if (toggle === "tab" || toggle === "pill") return true;
    for (let n = el, d = 0; n && n !== document.body && d < 3; n = n.parentElement, d++) {
      if (tabClass(n)) return true;
    }
    return false;
  };
  let cands = [...document.querySelectorAll(
      "a, button, li, [role=tab], [role=menuitem], [data-bs-toggle], [data-toggle]")]
    .filter(el => el.getClientRects().length && getComputedStyle(el).visibility !== "hidden")
    .filter(el => { const t = label(el); return t && t.length <= 40 && !skipRe.test(t); })
    .filter(el => !el.closest("td, th, [role=grid], [role=table]") && !opensElsewhere(el))
    .filter(looksLikeTab);
  cands = cands.filter(el => !cands.some(o => o !== el && el.contains(o)));  // innermost
  const isStrip = n => ["UL", "OL", "NAV"].includes(n.tagName) || tabClass(n) ||
    ["tablist", "menubar", "navigation"].includes(n.getAttribute("role"));
  const groups = new Map();
  for (const el of cands) {
    for (let n = el.parentElement, d = 0; n && n !== document.body && d < 4; n = n.parentElement, d++) {
      if (isStrip(n) && cands.filter(o => n.contains(o)).length >= 2) {
        if (!groups.has(n)) groups.set(n, []);
        groups.get(n).push(el);
        break;
      }
    }
  }
  const activeRe = /^(active|selected|current|is-active|is-selected|p-highlight)$|-(active|selected)$/i;
  const isActive = (el, strip) => {
    for (let n = el; n && n !== strip; n = n.parentElement) {
      if (n.getAttribute("aria-selected") === "true") return true;
      const cur = n.getAttribute("aria-current");
      if (cur && cur !== "false") return true;
      if ([...(n.classList || [])].some(c => activeRe.test(c))) return true;
    }
    return false;
  };
  const out = [];
  for (const [strip, members] of groups) {
    const active = members.filter(m => isActive(m, strip));
    const showing = active.length ? active : [members[0]];
    for (const el of members) {
      if (showing.includes(el) || out.length >= max) continue;
      el.setAttribute("data-scan-tab", String(out.length));
      out.push({id: String(out.length), label: label(el)});
    }
  }
  const order = [...document.querySelectorAll("[data-scan-tab]")].map(e => e.getAttribute("data-scan-tab"));
  return order.map(id => out[Number(id)]);
}"""


def _find_tabs(page) -> list[dict]:
    try:
        return page.evaluate(_FIND_TABS, [MAX_TAB_CLICKS, TAB_SKIP]) or []
    except Exception:
        return []


def _same_address(a: str, b: str) -> bool:
    """Same page: scheme, host and path agree (a tab may change the query or #part)."""
    return urlsplit(a)[:3] == urlsplit(b)[:3]


def _left_page(page, home: str, marked: bool = False) -> bool:
    """The page moved on: another address, or (when `marked`) a fresh load of it,
    which loses the marker _open_tabs sets."""
    if not _same_address(page.url, home):
        return True
    if not marked:
        return False
    try:
        return page.evaluate("() => window.__scanStay !== 1")
    except Exception:
        return True  # mid-navigation


def _open_tabs(page, home: str, clock: _Clock, say: Callable[[str], None], inflight: _Inflight,
               responses: list, calls_raw: list, reader: _FeedReader,
               calls: list[RecordedCall]) -> list[TabView]:
    """Click each tab (`_FIND_TABS`) and read what it loads. A click that takes
    the browser to another address is undone and what it loaded is dropped."""
    views: list[TabView] = []
    queue = _find_tabs(page)
    clicked = 0
    while queue and clicked < MAX_TAB_CLICKS and clock.ms() > TAB_RESERVE_MS:
        tab = queue.pop(0)
        clicked += 1
        start, call_start = len(responses), len(calls_raw)
        try:
            page.evaluate("() => { window.__scanStay = 1; }")
            target = page.locator(f'[data-scan-tab="{tab["id"]}"]')
            if not target.count():  # the strip was drawn again: find the tab by its label
                again = {t["label"]: t for t in _find_tabs(page)}
                if tab["label"] not in again:
                    continue
                queue = [again[t["label"]] for t in queue if t["label"] in again]
                target = page.locator(f'[data-scan-tab="{again[tab["label"]]["id"]}"]')
            say(f"Opening the '{tab['label']}' tab")
            inflight.touch()
            target.first.click(timeout=clock.ms(3000))
            _wait_quiet(page, inflight, clock, TAB_QUIET_MS)
            if _left_page(page, home, marked=True):
                if not _go_back(page, home, clock, inflight):
                    break
                del responses[start:], calls_raw[call_start:]
                reader.upto = min(reader.upto, len(responses))
                again = {t["label"]: t for t in _find_tabs(page)}
                queue = [again[t["label"]] for t in queue if t["label"] in again]
                continue
            for _ in range(TAB_SCROLLS):
                page.evaluate("window.scrollTo(0, document.body ? document.body.scrollHeight : 0)")
                _wait_quiet(page, inflight, clock, TAB_SCROLL_QUIET_MS)
            page.evaluate("window.scrollTo(0, 0)")
            reader.read(responses, tab=tab["label"])
            calls += _record_calls(calls_raw[len(calls):])
            html = page.content()
            if "<table" in html.lower():
                views.append(TabView(tab["label"], html))
        except Exception:
            log.debug("Tab %r could not be opened", tab.get("label"), exc_info=True)
    return views


def _go_back(page, home: str, clock: _Clock, inflight: _Inflight) -> bool:
    """Back to the page after a tab took us elsewhere; False when that failed."""
    try:
        page.go_back(wait_until="load", timeout=clock.ms(10_000))
    except Exception:
        pass
    if not _same_address(page.url, home):
        try:
            page.goto(home, wait_until="load", timeout=clock.ms(15_000))
        except Exception:
            return False
    _wait_quiet(page, inflight, clock, TAB_QUIET_MS)
    return _same_address(page.url, home)


def _export_candidates(page) -> list:
    try:
        indexes = page.evaluate(_FIND_EXPORTS, [EXPORT_PATTERN, sorted(FILE_EXTS), MAX_EXPORT_CLICKS])
    except Exception:
        return []
    everything = page.locator("button, a, [role=button]")
    return [everything.nth(i) for i in indexes]


def _click_exports(page, clock: _Clock) -> list[Fetched]:
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    downloads = []
    cap = settings.scrape_file_mb * MB
    start_url = page.url
    for element in _export_candidates(page):
        if clock.ms() <= 1000:
            break
        try:
            with page.expect_download(timeout=clock.ms(5000)) as info:
                element.click(timeout=clock.ms(3000))
            download = info.value
            path = download.path()
            if path and Path(path).stat().st_size <= cap:
                downloads.append(Fetched(url=download.url, final_url=download.url, status=200,
                                         content_type=None, content=Path(path).read_bytes(),
                                         filename=download.suggested_filename or "download"))
        except PlaywrightTimeout:
            pass
        except Exception:
            pass
        if page.url != start_url:
            break  # the click took us to another page; stop clicking here
    return downloads
