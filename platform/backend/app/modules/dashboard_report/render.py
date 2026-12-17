"""One report's HTML from one dashboard view (`dashboard.service.view`).

The page lays out the view's answer and nothing else: no number or sentence is
computed here. Charts are the dashboard's own ApexCharts options and Leaflet
map payloads, drawn by `templates/report.js` inside the printing browser.
Everything the page loads lives under BASE (served by `printer.py`).
"""
from __future__ import annotations

import base64
import re
from functools import lru_cache

from jinja2 import Environment, FileSystemLoader, pass_context, select_autoescape
from markupsafe import Markup

from app.modules.dashboard.charts import line
from app.modules.dashboard_report import designs, i18n
from app.modules.dashboard_report.languages import ENGLISH
from app.modules.forecast.estimate import FOOTNOTE

BASE = "https://report.invalid/"
EVIDENCE_TYPES = ("map", "ranking", "table")


def _css_string(value: object) -> Markup:
    """Text safe inside a CSS string in a <style> block."""
    text = re.sub(r"\s+", " ", str(value or ""))
    text = text.replace("\\", "\\\\").replace('"', '\\"').replace("<", "\\3C ").replace(">", "\\3E ")
    return Markup(text)


FLAG_WORDS = {"over_100": "above 100%", "negative": "negative value", "low_coverage": "few places reporting",
              "reported_only": "reported places only"}


@pass_context
def _flag_words(context, flags) -> str:
    t = context.get("t") or (lambda s: s)
    return "; ".join(t(FLAG_WORDS[f]) if f in FLAG_WORDS else str(f).replace("_", " ") for f in flags or [])


@lru_cache(maxsize=1)
def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(designs.TEMPLATES_DIR),
                      autoescape=select_autoescape(["html"]), trim_blocks=True, lstrip_blocks=True)
    env.filters["css_string"] = _css_string
    env.filters["flag_words"] = _flag_words
    return env


def _read(path) -> Markup:
    """Our own files (SVG art, CSS), inserted as they are."""
    return Markup(path.read_text())


def maps_for(view: dict) -> dict[str, dict]:
    """Every map outline the view's panels use, so the page needs no request for them."""
    from app.modules.dashboard import service as dashboard

    return {name: dashboard.map_geojson(name) for name in (view.get("meta") or {}).get("maps") or []}


def _evidence(view: dict) -> list[dict]:
    """Only the main indicator's map, ranking and full table are printed."""
    return [p for p in (view.get("sections") or {}).get("explore") or []
            if p.get("type") in EVIDENCE_TYPES]


def _charts(view: dict, t=lambda s: s) -> list[dict]:
    """Drawn boxes: small indicator trend lines (>=3 pts), one projection chart,
    and the Evidence map/ranking panels (tables print as HTML)."""
    out = []
    ins = view.get("insights") or {}
    for i, b in enumerate(ins.get("indicators") or []):
        pts = b.get("trend") or []
        if len(pts) >= 3:
            opt = line.trend([pt["label"].split(" · ")[0] for pt in pts],
                             [{"name": b.get("label") or "", "values": [pt["value"] for pt in pts]}],
                             b.get("unit") or "", None)
            opt["markers"] = {"size": 3}
            opt["xaxis"] = {"labels": {"show": True, "rotate": 0, "hideOverlappingLabels": True,
                                       "style": {"fontSize": "8.5px"}}, "axisTicks": {"show": False}}
            opt["yaxis"] = {"tickAmount": 2, "labels": {"style": {"fontSize": "8.5px"}}}
            opt["grid"] = {"padding": {"top": 2, "right": 8, "bottom": -2, "left": 4}}
            out.append({"id": f"ind-{i}", "panel": {"key": f"ind.{i}", "type": "trend",
                                                    "renderer": "apexcharts", "height": 120, "option": opt}})
    projs = ins.get("projections") or []
    if projs:
        p = projs[0]
        opt = line.projection(
            [pt["label"] for pt in p.get("points") or []],
            [pt["value"] for pt in p.get("points") or []],
            [pt["label"] for pt in p.get("projected") or []],
            [pt["value"] for pt in p.get("projected") or []],
            [pt["low"] for pt in p.get("projected") or []],
            [pt["high"] for pt in p.get("projected") or []],
            p.get("unit") or "",
        )
        for series in opt.get("series") or []:
            series["name"] = t(series["name"])
        out.append({"id": "projection", "panel": {"key": "insight.projection", "type": "projection",
                                                  "renderer": "apexcharts", "height": 230, "option": opt}})
    for i, p in enumerate(_evidence(view)):
        if p.get("renderer") != "table":
            out.append({"id": f"explore-{i}", "panel": p})
    return out


def _indicator_label(view: dict) -> str | None:
    """The chosen indicator's name as the view shows it (a card, else the Evidence titles)."""
    fid = (view.get("filters") or {}).get("indicator")
    for c in view.get("cards") or []:
        if c.get("id") == fid:
            return c.get("label")
    for p in (view.get("sections") or {}).get("explore") or []:
        if fid in (p.get("figures") or []) and p.get("title"):
            return p["title"].split(":")[0]
    return None


def html(view: dict, *, design: str, survey_name: str, maps: dict[str, dict], language: str = ENGLISH) -> str:
    """`language` only changes the fixed wording (`i18n`); the view's own texts are
    already in that language (`localize.view`)."""
    if design not in designs.DESIGNS:
        raise ValueError(f"Unknown design {design!r}.")
    d = designs.DESIGNS[design]
    folder = designs.TEMPLATES_DIR / "designs" / design
    t = i18n.text(language)
    charts = _charts(view, t)
    evidence = _evidence(view)
    by_panel = {c["panel"]["key"]: c["id"] for c in charts}
    payload = {"view": view, "charts": charts, "maps": maps, "palette": list(d.palette),
               "map_attribution": t("Boundaries: Census 2011 (DataMeet)")}
    return _env().get_template("report.html").render(
        view=view, design=d, survey_name=survey_name, indicator_label=_indicator_label(view),
        lang=language, t=t, footnote=FOOTNOTE,
        evidence=evidence, base=BASE, payload=payload,
        chart_id=lambda panel: by_panel.get(panel["key"]),
        tokens=_read(folder / "tokens.css"), base_css=_read(designs.TEMPLATES_DIR / "base.css"),
        page_art="data:image/svg+xml;base64," + base64.b64encode((folder / "page.svg").read_bytes()).decode(),
        cover_art=_read(folder / "cover.svg"), back_art=_read(folder / "back.svg"),
        cover_logo=designs.logo_file(d.logo), back_logo=designs.logo_file("normal"))
