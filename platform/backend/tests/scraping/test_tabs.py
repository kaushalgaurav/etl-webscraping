"""Dashboards that load a tab's data only when the tab is clicked: the browser
clicks each tab of a tab strip, waits for its data, and keeps it labelled with
the tab's name. Tab strips are recognised by their markup, never by site."""
import pytest

from app.models import ScrapeFinding
from app.modules.scraping import discover_browser, feeds
from app.modules.scraping.discover_browser import Feed
from app.modules.scraping.fetcher import Deadline

from tests.scraping import helpers

ROWS = [{"district": f"District {i}", "beds": i} for i in range(3)]

# show(name): ask /api/common and /api/<name>, as a dashboard tab would.
SHOW = """<div id="panel"></div><script>
function show(n) {
  fetch('/api/common').then(r => r.json());
  fetch('/api/' + n).then(r => r.json()).then(d => {
    document.getElementById('panel').textContent = JSON.stringify(d); });
}
show('one');
</script>"""


def page(body: str) -> str:
    return f"<html><head><title>Dash</title></head><body>{body}{SHOW}</body></html>"


def serve(httpserver, body: str, names=("one", "two", "three")) -> str:
    httpserver.expect_request("/api/common").respond_with_json({"data": ROWS})
    for name in names:
        httpserver.expect_request(f"/api/{name}").respond_with_json(
            {"data": [{**r, "tab": name} for r in ROWS]})
    httpserver.expect_request("/dash").respond_with_data(page(body), content_type="text/html")
    return httpserver.url_for("/dash")


def render(url, policy):
    return discover_browser.render(url, policy=policy, deadline=Deadline(60), click_exports=False)


def tabs_of(rendered) -> dict[str, str | None]:
    return {f.url.rsplit("/", 1)[1]: f.tab for f in rendered.feeds}


def asked(httpserver, path: str) -> int:
    return sum(1 for request, _ in httpserver.log if request.path == path)


@pytest.mark.browser
def test_aria_tabs_are_clicked_and_their_feeds_labelled(httpserver, loopback_ok, browser_ok):
    url = serve(httpserver, """<div role="tablist">
      <button role="tab" aria-selected="true" onclick="show('one')">Overview</button>
      <button role="tab" aria-selected="false" onclick="show('two')">Deliveries</button>
      <button role="tab" aria-selected="false" onclick="show('three')">Deaths</button></div>""")
    rendered = render(url, loopback_ok)
    # The same request made again by a later tab is kept once, under the first view.
    assert tabs_of(rendered) == {"common": None, "one": None, "two": "Deliveries", "three": "Deaths"}
    assert asked(httpserver, "/api/one") == 1  # the tab already showing is not clicked


@pytest.mark.browser
def test_tab_menu_styled_only_by_class_names(httpserver, loopback_ok, browser_ok):
    # PrimeNG-style tab menu: no role="tab", a "tab" class on the list items.
    url = serve(httpserver, """<ul class="p-tabmenu-nav">
      <li class="p-tabmenuitem p-highlight"><a onclick="show('one')">Overview</a></li>
      <li class="p-tabmenuitem"><a onclick="show('two')">Registrations</a></li></ul>""")
    assert tabs_of(render(url, loopback_ok)) == {"common": None, "one": None, "two": "Registrations"}


@pytest.mark.browser
def test_without_an_active_marker_the_first_tab_counts_as_showing(httpserver, loopback_ok, browser_ok):
    url = serve(httpserver, """<ul class="nav nav-pills">
      <li><a href="#a" data-bs-toggle="pill" onclick="show('one')">A</a></li>
      <li><a href="#b" data-bs-toggle="pill" onclick="show('two')">B</a></li></ul>""")
    rendered = render(url, loopback_ok)
    assert tabs_of(rendered)["two"] == "B" and asked(httpserver, "/api/one") == 1


@pytest.mark.browser
def test_things_that_are_not_tabs_are_not_clicked(httpserver, loopback_ok, browser_ok):
    url = serve(httpserver, """
      <button class="tab-toggle" onclick="show('lone')">More</button>
      <table class="table"><tr><td><button onclick="show('row')">View</button></td></tr>
                           <tr><td><button onclick="show('row')">View</button></td></tr></table>
      <div role="tablist"><button role="tab" aria-selected="true">Home</button>
        <button role="tab" onclick="show('logout')">Log out</button></div>""",
                names=("one", "lone", "row", "logout"))
    render(url, loopback_ok)
    assert asked(httpserver, "/api/lone") == 0  # a single "tab" is no tab strip
    assert asked(httpserver, "/api/row") == 0  # buttons in a table are not tabs
    assert asked(httpserver, "/api/logout") == 0  # never log out / delete / print


@pytest.mark.browser
def test_a_tab_that_opens_another_page_is_undone(httpserver, loopback_ok, browser_ok):
    httpserver.expect_request("/other").respond_with_data(
        "<html><body><script>fetch('/api/elsewhere')</script></body></html>", content_type="text/html")
    httpserver.expect_request("/api/elsewhere").respond_with_json({"data": ROWS})
    url = serve(httpserver, """<ul class="nav nav-tabs">
      <li><a class="active" href="#">Here</a></li>
      <li><a href="/other">Other page</a></li>
      <li><a href="#" onclick="history.pushState({}, '', '/routed'); show('three')">Routed</a></li>
      <li><a href="#" onclick="show('two')">Two</a></li></ul>""")
    rendered = render(url, loopback_ok)
    assert "elsewhere" not in tabs_of(rendered)  # a full page change is not this page
    assert "three" not in tabs_of(rendered)  # nor is an in-app change of address
    assert tabs_of(rendered)["two"] == "Two"
    assert rendered.final_url == url


@pytest.mark.browser
def test_html_table_shown_by_a_tab_is_found_and_found_again(db, httpserver, loopback_ok, browser_ok):
    helpers.serve(httpserver)
    rows = "".join(f"<tr><td>{d}</td><td>{v}</td></tr>" for d, v in helpers.DISTRICT_ROWS[:5])
    httpserver.expect_request("/frag").respond_with_data(
        f"<table><tr><th>District</th><th>Beds</th></tr>{rows}</table>", content_type="text/html")
    httpserver.expect_request("/app").respond_with_data(f"""<html><body>
      <div role="tablist"><button role="tab" aria-selected="true">Summary</button>
        <button role="tab" onclick="fetch('/frag').then(r => r.text()).then(t =>
          document.getElementById('p').innerHTML = t)">Beds</button></div>
      <div id="p"><p>Pick a tab</p></div></body></html>""", content_type="text/html")
    found = []
    for _ in range(2):  # a re-scan clicks the same tab and finds the same table
        scan = helpers.run(db, httpserver.url_for("/app"), loopback_ok, render="always")
        found.append([f for f in db.query(ScrapeFinding).filter_by(scan_id=scan.id)
                      if f.kind == "rendered_table"])
    [first], [again] = found
    assert first.locator == {"source": "page", "tab": "Beds", "table_index": 0}
    assert first.title.startswith("Beds tab") and first.rows == 5
    assert feeds.locator_matches(first.locator, again.locator)


def test_feed_from_a_tab_says_so_in_its_title_and_locator():
    feed = Feed("https://x/api/rows", "GET", {"data": ROWS}, tab="Deliveries")
    [table] = feeds.collect(feed, None, max_pages=1, max_bytes=10_000).tables
    assert table.title == "Deliveries tab · Data feed /api/rows $.data"
    assert table.locator["tab"] == "Deliveries"
    untabbed = {k: v for k, v in table.locator.items() if k != "tab"}
    assert feeds.locator_matches(untabbed, table.locator)  # refresh still finds older saves
