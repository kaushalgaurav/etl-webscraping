"""Readable names for live feed figures, code lists left out, Rename."""
import itertools
import json
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.llm import client as llm_client
from app.llm.client import FakeLlm, LlmReply
from app.main import app
from app.models import WebClean, WebMaster, WebRaw, WebTable
from app.modules.live_feeds import discover, labels, naming
from app.modules.scraping import scoring
from app.modules.workflows.etl import web_refresh
from app.modules.workflows.etl.config import WebTableMapping

from .conftest import FakeFetcher, fixture_text

client = TestClient(app)
_surveys = itertools.count(3600)
AS_OF = datetime(2026, 11, 25, 3, tzinfo=timezone.utc)
ABDM = "https://dashboard.abdm.gov.in/abdmservice/api/dashboard/healthstatewise/1.0"

# The shape of ABDM's headline cards and chart cards (trimmed from the real page).
PAGE = """
<html><body>
<div class="info-box"><div class="info-box-content">
  <span class="info-box-text">Ayushman Bharat Health Accounts (ABHA)</span>
  <div class="info-box-number">Today <b>1,96,484</b></div>
  <div class="info-box-number">Current Month (Nov) <b>58,17,125</b></div>
  <div class="info-box-number">Overall <b>98,97,53,978</b></div>
</div></div>
<div class="info-box"><div class="info-box-content">
  <span class="info-box-text">Verified Facilities on HFR</span>
  <div class="info-box-number">Overall <b>6,22,172</b></div>
</div></div>
<div class="card"><div class="card-header"><h3 class="card-title">ABHAs Created</h3>
  <table><tr><th>State/UT</th><th>ABHA Count</th></tr></table></div>
  <div class="card-body"><canvas></canvas></div></div>
<div class="card"><div class="card-header">
  <h3 class="card-title">% ABHAs Created Vs Est. Population (census-2022)</h3>
  <table><tr><th>State/UT</th><th>ABHA Count</th><th>Pop.</th><th>% ABHAs</th></tr></table></div>
  <div class="card-body"><canvas></canvas></div></div>
<div class="modal"><h4 class="modal-title">Departmental Login</h4></div>
</body></html>
"""


def rows_with(values: dict[str, list[float]]) -> list[dict]:
    n = len(next(iter(values.values())))
    return [{"place_text": f"S{i}", "values": {f: v[i] for f, v in values.items()}} for i in range(n)]


# --- 1. A list of state codes (the site's state drop-down) is not data -------------

def test_state_code_list_is_flagged_and_left_out():
    states = ["Bihar", "Assam", "Goa", "Kerala", "Punjab", "Sikkim", "Tripura", "Delhi",
              "Haryana", "Odisha", "Gujarat", "Manipur"]
    payload = {"list": [{"text": s, "value": str(i + 1)} for i, s in enumerate(states)]}
    locator = {"source": "feed", "feed_url": "https://x/api/statedist", "path": "$.list",
               "request": {"method": "POST", "body": "{}", "headers": {}}}
    fetcher = FakeFetcher(lambda m, u, b, h: (200, json.dumps(payload)))
    live = discover.describe(locator, payload, [], fetcher)
    assert live["code_list"] is True
    assert scoring.suggest({"numeric_share": 1.0, "live": live}, 12, 2) == "skip"


def test_real_figures_are_not_a_code_list():
    payload = json.loads(fixture_text("abdm_statewise.json"))
    locator = {"source": "feed", "feed_url": ABDM, "path": "$.list",
               "request": {"method": "POST", "body": "{}", "headers": {}}}
    fetcher = FakeFetcher(lambda m, u, b, h: (200, fixture_text("abdm_statewise.json")))
    live = discover.describe(locator, payload, [], fetcher)
    assert live["code_list"] is False


# --- 2. Names from the page ----------------------------------------------------------

def test_page_numbers_read_cards_with_their_title_and_qualifier():
    found = labels.page_numbers(PAGE)
    overall = next(n for n in found if n.value == 989753978)
    assert overall.title == "Ayushman Bharat Health Accounts (ABHA)"
    assert overall.qualifier == "Overall"
    assert any(n.value == 622172 and n.title == "Verified Facilities on HFR" for n in found)


def test_page_headings_keep_chart_titles_and_their_columns_not_dialogs():
    headings = labels.page_headings(PAGE)
    titles = [h["title"] for h in headings]
    assert "ABHAs Created" in titles and "Departmental Login" not in titles
    pop = next(h for h in headings if h["title"].startswith("% ABHAs"))
    assert pop["columns"] == ["State/UT", "ABHA Count", "Pop.", "% ABHAs"]


def test_a_count_whose_total_matches_a_card_takes_the_card_title():
    numbers = labels.page_numbers(PAGE)
    # The sources' state figures add up to within 2% of the card's "Overall".
    rows = rows_with({"value": [978354576 - 1000, 1000], "value2": [5.5, 7.5]})
    got = labels.match_totals({"value": "count", "value2": "rate"}, rows, numbers)
    assert got == {"value": {"name": "Ayushman Bharat Health Accounts (ABHA)", "how": "page",
                             "evidence": "Overall 98,97,53,978"}}


def test_no_name_when_no_card_is_close():
    numbers = labels.page_numbers(PAGE)
    rows = rows_with({"value": [5_000_000, 1000]})
    assert labels.match_totals({"value": "count"}, rows, numbers) == {}


def test_assistant_guesses_only_from_the_page_headings():
    headings = labels.page_headings(PAGE)
    pop = next(i for i, h in enumerate(headings) if h["title"].startswith("% ABHAs"))
    reply = {"feeds": [{"id": 0, "fields": {
        "value2": {"heading": pop, "column": "Pop."},
        "value": {"heading": 99, "column": None},          # not a heading on the page
        "hfrTotal": {"heading": pop, "column": "Made up"}}}]}  # not one of its columns
    llm_client.set_client(FakeLlm([LlmReply(content=json.dumps(reply))]))
    try:
        feeds = [{"name": "healthstatewise ABHASatur", "level": "state",
                  "indicators": {"value": "count", "value2": "count", "hfrTotal": "count"},
                  "sample": [{"place": "Bihar", "values": {"value": 1, "value2": 2, "hfrTotal": 3}}],
                  "labels": {}}]
        got = naming.guess(feeds, headings)
    finally:
        llm_client.set_client(None)
    assert got == {0: {
        "value2": {"name": "Pop. — % ABHAs Created Vs Est. Population (census-2022)",
                   "how": "assistant"},
        "hfrTotal": {"name": "% ABHAs Created Vs Est. Population (census-2022)", "how": "assistant"}}}


def test_no_guess_when_the_model_is_unavailable():
    class Down(FakeLlm):
        def chat(self, *a, **k):
            raise llm_client.LlmUnavailable("no key")
    llm_client.set_client(Down([]))
    try:
        assert naming.guess([{"name": "x", "level": "state", "indicators": {"value": "count"},
                              "sample": [], "labels": {}}], [{"title": "T", "columns": []}]) == {}
    finally:
        llm_client.set_client(None)


# --- 3. Rename ------------------------------------------------------------------------

def feed_table(db, survey):
    t = WebTable(survey_id=survey, name="healthstatewise HITS", page_url="https://x",
                 source_locator={}, kind="feed", status="cleaned",
                 indicator_meta={"value": {"name": "value", "kind": "count"}})
    db.add(t); db.commit()
    common = dict(survey_id=survey, web_table_id=t.id, state_id=10, state_name="Bihar",
                  year="2026-2027", level="state", as_of=AS_OF)
    db.add(WebRaw(survey_id=survey, web_table_id=t.id, row_number=1, place_text="Bihar",
                  state_text="Bihar", year_text="2026-2027", column_name="value",
                  value_text="5", level="state", as_of=AS_OF))
    db.add(WebClean(**common, indicator="value", value=5.0, matched=True))
    db.add(WebMaster(**common, indicator="value", value=5.0, place_key="s:10"))
    db.commit()
    return t


def test_rename_a_feed_table_and_its_figures_everywhere(db):
    s = next(_surveys)
    t = feed_table(db, s)
    r = client.patch(f"/warehouse/web/tables/{t.key}", json={
        "name": "ABHA accounts", "indicators": {"value": {"name": "ABHA accounts", "kind": "count"}}})
    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.get(WebTable, t.id).name == "ABHA accounts"
    # same kind as stored: a rename only, the dictionary may still decide the kind
    assert db.get(WebTable, t.id).indicator_meta == {"value": {"name": "ABHA accounts", "kind": "count"}}
    assert {x.column_name for x in db.query(WebRaw).filter_by(web_table_id=t.id)} == {"ABHA accounts"}
    assert {x.indicator for x in db.query(WebClean).filter_by(web_table_id=t.id)} == {"ABHA accounts"}
    assert {x.indicator for x in db.query(WebMaster).filter_by(web_table_id=t.id)} == {"ABHA accounts"}
    assert "merge again" in r.json()["note"].lower()


def test_rename_marks_only_a_changed_kind_as_a_persons_choice(db):
    t = feed_table(db, next(_surveys))
    r = client.patch(f"/warehouse/web/tables/{t.key}", json={"indicators": {"value": {"name": "ABHA %", "kind": "rate"}}})
    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.get(WebTable, t.id).indicator_meta["value"] == {"name": "ABHA %", "kind": "rate", "set_by": "admin"}
    r = client.patch(f"/warehouse/web/tables/{t.key}", json={"indicators": {"value": {"name": "ABHA share", "kind": "rate"}}})
    db.expire_all()
    assert db.get(WebTable, t.id).indicator_meta["value"]["set_by"] == "admin"  # kept by a later rename


def test_rename_refuses_an_empty_name_or_a_name_already_used(db):
    s = next(_surveys)
    t = feed_table(db, s)
    other = WebTable(survey_id=s, name="Taken", page_url="https://x", source_locator={})
    db.add(other); db.commit()
    assert client.patch(f"/warehouse/web/tables/{t.key}", json={"name": "  "}).status_code == 422
    assert client.patch(f"/warehouse/web/tables/{t.key}", json={"name": "taken"}).status_code == 409
    assert client.patch("/warehouse/web/tables/00000000-0000-0000-0000-000000000000",
                        json={"name": "x"}).status_code == 404


def test_rename_refuses_two_figures_with_the_same_name(db):
    s = next(_surveys)
    t = feed_table(db, s)
    t.indicator_meta = {"value": {"name": "value", "kind": "count"},
                        "value2": {"name": "value2", "kind": "count"}}
    db.commit()
    r = client.patch(f"/warehouse/web/tables/{t.key}", json={"indicators": {
        "value": {"name": "Same"}, "value2": {"name": "same"}}})
    assert r.status_code == 422


def test_listed_tables_carry_their_figures(db):
    s = next(_surveys)
    feed_table(db, s)
    listed = client.get("/warehouse/web/tables", params={"survey_id": s}).json()
    assert listed[0]["indicators"] == {"value": {"name": "value", "kind": "count"}}


def test_a_browser_rescan_keeps_the_renamed_name(db):
    s = next(_surveys)
    t = feed_table(db, s)
    t.name = "ABHA accounts"
    db.commit()
    mapping = WebTableMapping(locator={}, name="healthstatewise HITS")
    item = web_refresh.rescan_item(mapping, "finding-key", t)
    assert item["name"] == "ABHA accounts"
    assert item["indicators"] == t.indicator_meta


def test_columns_shown_as_sort_buttons_are_read_too():
    html = """<div class="card"><div class="card-header"><h3 class="card-title">
      <span>% Verified Health Facilities Vs NHRR Data (2018)</span></h3>
      <div><button>State/UT</button><button>Verified</button><button>HFR Total</button>
      <button>% Verified</button></div></div><div class="card-body"><canvas></canvas></div></div>"""
    (h,) = labels.page_headings(html)
    assert h["columns"] == ["State/UT", "Verified", "HFR Total", "% Verified"]


def test_a_single_letter_after_a_number_is_not_billions():
    assert labels.parse_number("3 B") is None
    assert labels.parse_number("58.2 L") is None
    assert labels.parse_number("1.2 Cr") == 12_000_000
    assert labels.parse_number("5.8 Lakh") == 580_000


NHA_PAGE = """
<div class="card"><h5>Ayushman Cards Created</h5>
  <div class="row">
    <div><span>Overall</span><b>49,84,37,129</b></div>
    <div><span>Last 30 Days</span><b>31,34,730</b></div>
    <div><span>Yesterday</span><b>1,38,348</b></div>
  </div></div>
<div class="card"><h5>Hospitals Empanelled under AB PM-JAY</h5>
  <div class="row"><div><span>Public</span><b>20,845</b></div>
  <div><span>Private</span><b>18,858</b></div></div></div>
"""


def test_filter_labels_beside_a_number_are_not_its_title():
    found = {n.text: n for n in labels.page_numbers(NHA_PAGE)}
    assert found["49,84,37,129"].title == "Ayushman Cards Created"
    assert found["49,84,37,129"].qualifier == "Overall"
    assert found["31,34,730"].title == "Ayushman Cards Created"
    assert found["20,845"].title == "Hospitals Empanelled under AB PM-JAY"
    assert found["20,845"].qualifier == "Public"


def test_renaming_never_sends_a_nul_character(db):
    """Postgres refuses NUL in text; the swap placeholders must not use it."""
    from sqlalchemy import event
    s = next(_surveys)
    t = feed_table(db, s)
    t.indicator_meta = {"value": {"name": "value", "kind": "count"},
                        "value2": {"name": "value2", "kind": "count"}}
    db.commit()
    sent = []

    def watch(conn, cursor, statement, params, context, executemany):
        sent.append(repr(params))
    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", watch)
    try:
        r = client.patch(f"/warehouse/web/tables/{t.key}", json={"indicators": {
            "value": {"name": "value2"}, "value2": {"name": "value"}}})  # a swap
    finally:
        event.remove(engine, "before_cursor_execute", watch)
    assert r.status_code == 200, r.text
    assert not any("\\x00" in p for p in sent)
