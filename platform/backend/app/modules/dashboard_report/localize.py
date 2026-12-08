"""A dashboard view with every text the report prints in another language.

Works on a copy, only on the fields `templates/report.html` (and the charts it
draws) print. Ids, keys, filters, colours and map area names (they key the map
outlines) stay as they are; tooltips aren't printed, so they stay English.
Numbers are never translated: values keep their digits and only their unit
word changes (`i18n.value_text`); sentences go through the translator, which
keeps the English when a translation changes a number.
"""
from __future__ import annotations

import copy

from app.modules.dashboard_report import i18n
from app.modules.dashboard_report.languages import ENGLISH

PRINTED_PANELS = ("map", "ranking", "table")   # render.EVIDENCE_TYPES


class _Swap:
    def __init__(self, translator):
        self.tr = translator
        self.code = translator.language.code

    def sentence(self, obj: dict | None, key: str, kind: str = "sentence") -> None:
        if isinstance(obj, dict) and isinstance(obj.get(key), str):
            obj[key] = self.tr.text(obj[key], kind=kind)

    def place(self, obj: dict | None, key: str) -> None:
        if isinstance(obj, dict) and isinstance(obj.get(key), str):
            obj[key] = self.tr.place(obj[key])

    def value(self, obj: dict | None, key: str) -> None:
        if isinstance(obj, dict) and isinstance(obj.get(key), str):
            obj[key] = i18n.value_text(obj[key], self.code)

    def source(self, name: str) -> str:
        return i18n.fixed(name, self.code) or self.tr.text(name, kind="label")


def _items(obj, key) -> list:
    value = (obj or {}).get(key) if isinstance(obj, dict) else None
    return value if isinstance(value, list) else []


def _cards(s: _Swap, cards: list) -> None:
    for c in cards:
        s.sentence(c, "label", "label")
        s.value(c, "value_text")
        s.value(c, "change_text")
        s.sentence(c, "period_text")
        s.sentence(c, "definition")
        for f in _items(c, "flags"):
            s.sentence(f, "text")


def _insights(s: _Swap, ins: dict) -> None:
    for item in _items(ins, "overall"):
        s.sentence(item, "sentence")
    focus = ins.get("focus") or {}
    s.sentence(focus.get("district"), "sentence")
    for p in _items(focus, "places"):
        s.place(p, "place")
        s.sentence(p, "sentence")
    for item in _items(focus, "indicators"):
        s.sentence(item, "sentence")
    for block in _items(ins, "indicators"):
        s.sentence(block, "label", "label")
        s.value(block, "value_text")
        for item in _items(block, "insights"):
            s.sentence(item, "sentence")
    for p in _items(ins, "projections"):
        s.sentence(p, "label", "label")
        s.sentence(p, "sentence")
    if isinstance(ins.get("notes"), list):
        ins["notes"] = [s.tr.text(n) if isinstance(n, str) else n for n in ins["notes"]]


def _panel(s: _Swap, p: dict) -> None:
    s.sentence(p, "title")
    s.sentence(p, "why")
    for f in _items(p, "flags"):
        s.sentence(f, "text")
    for r in _items(p, "rows"):
        s.place(r, "place")
        s.value(r, "value_text")
        s.value(r, "change_text")
    option = p.get("option") or {}
    for series in _items(option, "series"):
        s.sentence(series, "name", "label")
        for point in _items(series, "data"):
            s.place(point, "x")
            s.value(point, "text")
    xaxis = option.get("xaxis") or {}
    if isinstance(xaxis.get("categories"), list):
        xaxis["categories"] = [s.tr.place(c) if isinstance(c, str) else c for c in xaxis["categories"]]
    for note in _items(option.get("annotations") or {}, "xaxis"):
        s.place(note.get("label"), "text")


def view(view: dict, translator) -> dict:
    """The view as the report prints it in the translator's language (a copy)."""
    if translator.language.code == ENGLISH:
        return view
    out = copy.deepcopy(view)
    s = _Swap(translator)
    s.place(out.get("scope"), "name")
    s.sentence(out.get("period"), "label")
    s.sentence(out.get("previous_period"), "label")
    s.sentence(out.get("filters"), "theme", "label")
    meta = out.setdefault("meta", {})
    meta["sources"] = [s.source(x) for x in meta.get("sources") or []]
    if isinstance(meta.get("generated_at"), str):
        meta["generated_year"] = meta["generated_at"][7:11]   # the cover's year when the period has none
    for key in ("generated_at", "merged_at"):
        if isinstance(meta.get(key), str):
            meta[key] = i18n.date_text(meta[key], s.code)
    _cards(s, _items(out, "cards"))
    _insights(s, out.get("insights") or {})
    for n in _items(out, "notes"):
        s.sentence(n, "text")
        if isinstance(n.get("places"), list):
            n["places"] = [translator.place(x) for x in n["places"]]
    for p in _items(out.get("sections") or {}, "explore"):
        if p.get("type") in PRINTED_PANELS:
            _panel(s, p)
    meta["language"] = translator.language.code
    meta["kept_english"] = translator.kept_english
    return out
