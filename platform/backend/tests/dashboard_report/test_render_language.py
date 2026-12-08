"""The report page in English (as before) and in Hindi (fixed wording, font, lang)."""
import pytest

from app.modules.dashboard import service
from app.modules.dashboard.scope import Filters
from app.modules.dashboard_report import designs, render
from tests.dashboard import helpers as h
from tests.dashboard_report.test_render import _payload


@pytest.fixture
def view(db, monkeypatch):
    ctx = h.context()
    monkeypatch.setattr(service, "get_context", lambda db, sid: ctx)
    return service.view(db, 1, Filters(state="Bihar"), list(service.SECTIONS) + ["insights"])


def _page(view, **kw):
    return render.html(view, design="blocks", survey_name="Review", maps=render.maps_for(view), **kw)


def test_english_page_keeps_its_wording(view):
    out = _page(view)
    assert '<html lang="en">' in out
    assert "At a Glance" in out and "Notes &amp; Sources" in out
    assert '"page " counter(page) " of " counter(pages)' in out
    assert "Sarvam" not in out


def test_hindi_page_uses_fixed_wording_and_font(view):
    out = _page(dict(view, meta={**view["meta"], "language": "hi", "kept_english": 2}), language="hi")
    assert '<html lang="hi">' in out
    assert "एक नज़र में" in out and "At a Glance" not in out
    assert '"पृष्ठ " counter(page) " / " counter(pages)' in out
    assert "सारांश रिपोर्ट" in out
    assert "Sarvam" in out
    assert "2 पाठ अंग्रेज़ी में ही दिखाए गए हैं" in out


def test_font_file_is_a_servable_asset():
    assert "NotoSansDevanagari.ttf" in designs.asset_names()
    css = (designs.TEMPLATES_DIR / "base.css").read_text()
    assert '"Noto Sans Devanagari"' in css and "NotoSansDevanagari.ttf" in css


def test_hindi_page_has_no_letter_spacing_and_a_hindi_map_credit(view):
    out = _page(dict(view, meta={**view["meta"], "language": "hi"}), language="hi")
    assert 'html:not([lang="en"]) .proj-tag' in out
    assert _payload(out)["map_attribution"] == "सीमाएँ: जनगणना 2011 (DataMeet)"
    assert _payload(_page(view))["map_attribution"] == "Boundaries: Census 2011 (DataMeet)"


def test_projection_legend_in_hindi(view):
    view = dict(view, insights={**(view.get("insights") or {}), "projections": [{
        "label": "X", "sentence": "s", "n": 3, "unit": "%",
        "points": [{"label": "2023", "value": 1.0}, {"label": "2024", "value": 2.0}],
        "projected": [{"label": "2025", "value": 3.0, "low": 2.5, "high": 3.5}]}]})
    charts = {c["id"]: c for c in _payload(_page(view, language="hi"))["charts"]}
    names = [s["name"] for s in charts["projection"]["panel"]["option"]["series"]]
    assert names == ["वास्तविक", "अनुमान", "संभावित न्यूनतम", "संभावित अधिकतम"]
    english = {c["id"]: c for c in _payload(_page(view))["charts"]}
    assert [s["name"] for s in english["projection"]["panel"]["option"]["series"]][0] == "Actual"


def test_cover_year_comes_from_the_english_date(view):
    v = dict(view, period={**view["period"], "year": None},
             meta={**view["meta"], "generated_at": "04 दिसंबर 2026, 02:32 PM IST", "generated_year": "2026"})
    assert '<p class="year">2026</p>' in _page(v, language="hi")
