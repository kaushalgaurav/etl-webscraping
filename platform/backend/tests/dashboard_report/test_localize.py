"""localize.view: every text a report prints, swapped for the language's; ids and keys untouched."""
from app.modules.dashboard_report import i18n, localize
from app.modules.dashboard_report.languages import LANGUAGES


class FakeTranslator:
    """Marks translated texts with a prefix so tests can see what was swapped."""

    def __init__(self, code="hi"):
        self.language = LANGUAGES[code]
        self.kept_english = 2
        self.calls: list[tuple[str, str]] = []

    def text(self, text, kind="sentence"):
        self.calls.append((kind, text))
        return f"HI[{text}]" if text else text

    def place(self, name):
        self.calls.append(("place", name))
        return f"P[{name}]" if name else name


def _view():
    return {
        "scope": {"type": "state", "name": "Meghalaya"},
        "period": {"key": "2026-2027", "label": "Latest published (01 Dec 2026)"},
        "previous_period": None,
        "filters": {"theme": "Maternal health", "state": "Meghalaya"},
        "meta": {"sources": ["Website", "Census"], "generated_at": "04 Dec 2026", "maps": ["in-17-districts"]},
        "cards": [{"id": "f1", "label": "Maternal deaths per 1,000 deliveries", "value_text": "116.24 Cr",
                   "change_text": "+0.9 pts", "period_text": "total up to 01 Dec 2026",
                   "definition": "Maternal deaths ÷ Deliveries × 1,000",
                   "flags": [{"type": "no_period", "text": "total up to 01 Dec 2026"}]}],
        "insights": {
            "overall": [{"sentence": "East Khasi Hills is in the top fifth on 3 or more indicators."}],
            "focus": {"places": [{"place": "East Garo Hills", "sentence": "East Garo Hills: behind."}],
                      "indicators": [{"sentence": "Anaemia needs attention."}]},
            "indicators": [{"label": "Infant deaths", "value_text": "13.7",
                            "insights": [{"sentence": "13.7 in Meghalaya."}]}],
            "projections": [{"label": "Infant deaths", "sentence": "At the current pace…"}],
            "notes": ["Straight lines only."],
        },
        "notes": [{"type": "unmatched_places", "text": "Places not matched", "places": ["Ri Bhoi"]}],
        "sections": {"explore": [
            {"type": "map", "title": "Maternal deaths by district", "why": "Rate → shaded map",
             "flags": [{"text": "total up to 01 Dec 2026"}],
             "map": {"name": "in-17-districts", "areas": [{"name": "East Garo Hills", "tip": "x"}],
                     "legend": [{"label": "1.48 – 1.70"}]}},
            {"type": "ranking", "title": "Districts ranked", "why": "sorted bars",
             "option": {"series": [{"name": "value", "data": [{"x": "Ribhoi", "text": "1.48", "tip": "t"}]}],
                        "annotations": {"xaxis": [{"label": {"text": "Meghalaya"}}]}}},
            {"type": "table", "title": "All districts", "why": "every value",
             "rows": [{"place": "Ribhoi", "value_text": "1.5 L", "change_text": None}]},
            {"type": "place_indicator", "title": "Not printed"},
        ]},
    }


def test_hindi_view_swaps_printed_texts():
    out = localize.view(_view(), FakeTranslator())
    assert out["scope"]["name"] == "P[Meghalaya]"
    assert out["period"]["label"] == "HI[Latest published (01 Dec 2026)]"
    assert out["cards"][0]["label"] == "HI[Maternal deaths per 1,000 deliveries]"
    assert out["cards"][0]["value_text"] == "116.24 करोड़"
    assert out["cards"][0]["change_text"] == "+0.9 अंक"
    assert out["insights"]["indicators"][0]["insights"][0]["sentence"] == "HI[13.7 in Meghalaya.]"
    assert out["insights"]["focus"]["places"][0]["place"] == "P[East Garo Hills]"
    assert out["notes"][0]["places"] == ["P[Ri Bhoi]"]
    assert out["meta"]["sources"] == ["वेबसाइट", "जनगणना"]
    ranking = out["sections"]["explore"][1]
    assert ranking["option"]["series"][0]["data"][0]["x"] == "P[Ribhoi]"
    assert ranking["option"]["annotations"]["xaxis"][0]["label"]["text"] == "P[Meghalaya]"
    assert out["sections"]["explore"][2]["rows"][0]["value_text"] == "1.5 लाख"
    assert out["meta"]["language"] == "hi" and out["meta"]["kept_english"] == 2


def test_keys_ids_and_map_area_names_stay_english():
    out = localize.view(_view(), FakeTranslator())
    assert out["sections"]["explore"][0]["map"]["areas"][0]["name"] == "East Garo Hills"
    assert out["filters"]["state"] == "Meghalaya"
    assert out["period"]["key"] == "2026-2027"
    assert out["cards"][0]["id"] == "f1"
    assert out["sections"]["explore"][3]["title"] == "Not printed"


def test_the_original_view_is_not_changed():
    view = _view()
    localize.view(view, FakeTranslator())
    assert view["scope"]["name"] == "Meghalaya"


def test_english_is_returned_unchanged_without_calls():
    fake = FakeTranslator("en")
    view = _view()
    assert localize.view(view, fake) == view
    assert fake.calls == []


def test_value_text_words():
    assert i18n.value_text("116.24 Cr", "hi") == "116.24 करोड़"
    assert i18n.value_text("2.15 L", "hi") == "2.15 लाख"
    assert i18n.value_text("-1.2 pts", "hi") == "-1.2 अंक"
    assert i18n.value_text("Lakshadweep", "hi") == "Lakshadweep"
    assert i18n.value_text("116.24 Cr", "en") == "116.24 Cr"


def test_fixed_headings():
    t = i18n.text("hi")
    assert t("At a Glance") == "एक नज़र में"
    assert t("Figure {n}", n=3) == "चित्र 3"
    assert i18n.text("en")("Figure {n}", n=3) == "Figure 3"
    assert t("Something not listed") == "Something not listed"


def test_dates_use_fixed_month_names_and_keep_the_year():
    fake = FakeTranslator()
    out = localize.view(_view(), fake)
    assert out["meta"]["generated_at"] == "04 दिसंबर 2026"
    assert out["meta"]["generated_year"] == "2026"
    assert ("sentence", "04 Dec 2026") not in fake.calls
