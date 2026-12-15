"""Report HTML built from one dashboard view, per design."""
import base64
import html
import json
import re

import pytest

from app.modules.dashboard import service
from app.modules.dashboard.scope import Filters
from app.modules.dashboard_report import designs, render
from tests.dashboard import helpers as h


@pytest.fixture
def ctx(monkeypatch):
    box = {"ctx": h.context()}
    monkeypatch.setattr(service, "get_context", lambda db, sid: box["ctx"])
    return box


def _payload(out: str) -> dict:
    m = re.search(r'<script id="report-data" type="application/json">(.*?)</script>', out, re.S)
    return json.loads(m.group(1))


def _before_data(out: str) -> str:
    return out.split('<script id="report-data"')[0]


def test_cards_findings_notes_in_document(db, ctx):
    v = service.view(db, 1, Filters(state="Bihar"), list(service.SECTIONS) + ["insights"])
    out = render.html(v, design="blocks", survey_name="Maternal health review", maps=render.maps_for(v))
    data = _payload(out)
    assert data["view"]["cards"] == v["cards"]
    for c in v["cards"]:
        assert html.escape(c["label"]) in out and html.escape(c["value_text"]) in out
    for i in v["insights"]["overall"]:
        assert html.escape(i["sentence"]) in out
    for n in v["notes"]:
        assert html.escape(n["text"]) in out
    assert "Maternal health review" in out
    for title in ("At a Glance", "The story in brief", "Overall insights", "Where to focus",
                  "Indicator by indicator", "Evidence in Brief", "Notes &amp; Sources"):
        assert title in out
    assert "Key Findings" not in out
    assert set(data["maps"]) == {"in-10-districts"}


def test_every_chart_has_a_box(db, ctx):
    v = service.view(db, 1, Filters(state="Bihar"), list(service.SECTIONS) + ["insights"])
    out = render.html(v, design="blocks", survey_name="S", maps=render.maps_for(v))
    charts = _payload(out)["charts"]
    drawn = [p for p in v["sections"]["explore"] if p["type"] in ("map", "ranking")]
    trends = [b for b in v["insights"]["indicators"] if len(b["trend"]) >= 3]
    proj = 1 if v["insights"]["projections"] else 0
    assert len(charts) == len(drawn) + len(trends) + proj
    for c in charts:
        assert f'data-chart="{c["id"]}"' in out
    table = next(p for p in v["sections"]["explore"] if p["renderer"] == "table")
    for row in table["rows"]:
        assert html.escape(row["place"]) in _before_data(out)


def test_place_names_escaped(db, ctx):
    v = service.view(db, 1, Filters(state="Bihar"))
    v["scope"]["name"] = "Daman & Diu <x>"
    out = render.html(v, design="triangles", survey_name="A & B", maps={})
    head = _before_data(out)
    assert "Daman &amp; Diu &lt;x&gt;" in head and "<x>" not in head and "A &amp; B" in head
    assert "</style" not in head.split("<style>", 1)[1].split("</style>", 1)[0]


def test_no_outside_addresses(db, ctx):
    v = service.view(db, 1, Filters())
    out = render.html(v, design="mosaic", survey_name="S", maps=render.maps_for(v))
    found = re.findall(r"https?://[^\s\"')<]+", out)
    assert not [u for u in found if not u.startswith(render.BASE) and "www.w3.org" not in u]


def test_each_design_uses_its_tokens_and_art(db, ctx):
    v = service.view(db, 1, Filters())
    for key in designs.DESIGNS:
        out = render.html(v, design=key, survey_name="S", maps={})
        tokens = (designs.TEMPLATES_DIR / "designs" / key / "tokens.css").read_text()
        heading = re.search(r"--heading: (#[0-9A-Fa-f]{6})", tokens).group(1)
        art = base64.b64encode((designs.TEMPLATES_DIR / "designs" / key / "page.svg").read_bytes()).decode()
        assert heading in out and f"data:image/svg+xml;base64,{art}" in out   # inline: Chrome skips @page URLs
        assert _payload(out)["palette"] == list(designs.DESIGNS[key].palette)


def test_unknown_design_refused(db, ctx):
    v = service.view(db, 1, Filters())
    with pytest.raises(ValueError, match="Unknown design"):
        render.html(v, design="neon", survey_name="S", maps={})


def test_no_overall_no_overall_page(db, ctx):
    v = service.view(db, 1, Filters(), list(service.SECTIONS) + ["insights"])
    v["insights"]["overall"] = []
    v["insights"]["focus"] = {"places": [], "indicators": [], "district": None}
    out = _before_data(render.html(v, design="blocks", survey_name="S", maps={}))
    assert "Overall insights" not in out and "Where to focus" not in out and "The story in brief" not in out


def test_logo_only_when_the_file_exists(db, ctx, monkeypatch):
    v = service.view(db, 1, Filters())
    monkeypatch.setattr(designs, "logo_file", lambda variant: None)
    assert "sambodhi-logo" not in render.html(v, design="mosaic", survey_name="S", maps={})
    monkeypatch.setattr(designs, "logo_file", lambda variant: f"sambodhi-logo{'-reversed' if variant == 'reversed' else ''}.png")
    out = render.html(v, design="mosaic", survey_name="S", maps={})
    assert 'src="assets/sambodhi-logo-reversed.png"' in out and 'src="assets/sambodhi-logo.png"' in out


def test_table_flags_in_words(db, ctx):
    v = service.view(db, 1, Filters(state="Bihar"))
    out = _before_data(render.html(v, design="blocks", survey_name="S", maps={}))
    assert "over_100" not in out and "above 100%" in out


def test_card_flag_not_repeating_the_period_text(db, ctx):
    v = service.view(db, 1, Filters(state="Bihar"))
    card = v["cards"][0]
    card.update(period_text="total up to 01 Dec 2026", fixed_reference=False, change_text=None)
    card["flags"] = [{"type": "undated", "text": "total up to 01 Dec 2026", "places": []}]
    out = _before_data(render.html(v, design="blocks", survey_name="S", maps={}))
    assert out.count("total up to 01 Dec 2026") == 1


def test_insight_pages_and_fewer_charts(db, ctx):
    v = service.view(db, 1, Filters(state="Bihar"), list(service.SECTIONS) + ["insights"])
    out = render.html(v, design="blocks", survey_name="S", maps=render.maps_for(v))
    for title in ("The story in brief", "Overall insights", "Where to focus", "Indicator by indicator"):
        assert title in out
    kinds = {c["panel"]["type"] for c in _payload(out)["charts"]}
    assert kinds <= {"map", "ranking", "trend", "projection"} and "place_indicator" not in kinds
    for b in v["insights"]["indicators"]:
        for i in b["insights"]:
            assert html.escape(i["sentence"]) in out


def test_insight_text_escaped_and_id_labels_left_out(db, ctx):
    v = service.view(db, 1, Filters(state="Bihar"), list(service.SECTIONS) + ["insights"])
    v["insights"]["overall"][0]["sentence"] = "A & B <c>"
    out = _before_data(render.html(v, design="blocks", survey_name="S", maps={}))
    assert "A &amp; B &lt;c&gt;" in out and "<c>" not in out


def test_looking_ahead_only_with_projections(db, ctx):
    v = service.view(db, 1, Filters(state="Bihar"), list(service.SECTIONS) + ["insights"])
    v["insights"]["projections"] = []
    assert "Looking ahead" not in render.html(v, design="blocks", survey_name="S", maps={})


def test_worse_on_is_a_dash_without_an_earlier_period(db, ctx):
    v = service.view(db, 1, Filters(), list(service.SECTIONS) + ["insights"])
    assert v["insights"]["focus"]["places"]
    for p in v["insights"]["focus"]["places"]:
        p["worse"] = None
    out = render.html(v, design="blocks", survey_name="S", maps={})
    table = out.split("Where to focus", 1)[1].split("</table>", 1)[0]
    assert "<td>—</td>" in table and "None" not in table


def test_looking_ahead_page_shows_the_estimate_footnote(db, ctx):
    from app.modules.forecast import estimate
    v = service.view(db, 1, Filters(state="Bihar"), list(service.SECTIONS) + ["insights"])
    v["insights"]["projections"] = [{
        "figure": "KPI-10", "label": "Institutional delivery rate", "unit": "%",
        "sentence": "Estimate for 2020-2021: about 70% (likely 66%–74%, about 8 in 10).", "numbers": [], "n": 2,
        "points": [{"label": "2018-2019", "value": 60.0}, {"label": "2019-2020", "value": 62.0}],
        "projected": [{"label": "2020-2021", "value": 70.0, "low": 66.0, "high": 74.0}]}]
    out = render.html(v, design="blocks", survey_name="S", maps={})
    assert "Looking ahead" in out and estimate.FOOTNOTE in out and "Straight-line" not in out
    names = [s["name"] for s in next(c for c in render._charts(v)
                                      if c["id"] == "projection")["panel"]["option"]["series"]]
    assert names == ["Actual", "Estimate", "Likely low", "Likely high"]
