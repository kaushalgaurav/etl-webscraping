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

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

from app.modules.dashboard_report import designs

BASE = "https://report.invalid/"


def _css_string(value: object) -> Markup:
    """Text safe inside a CSS string in a <style> block."""
    text = re.sub(r"\s+", " ", str(value or ""))
    text = text.replace("\\", "\\\\").replace('"', '\\"').replace("<", "\\3C ").replace(">", "\\3E ")
    return Markup(text)


FLAG_WORDS = {"over_100": "above 100%", "negative": "negative value", "low_coverage": "few places reporting",
              "reported_only": "reported places only"}


def _flag_words(flags) -> str:
    return "; ".join(FLAG_WORDS.get(f, str(f).replace("_", " ")) for f in flags or [])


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


def _charts(view: dict) -> list[dict]:
    """Each drawn panel with the id of its box: findings' own charts, then Where to act,
    then Evidence (table panels are printed as tables, not drawn)."""
    out = []
    for i, f in enumerate(view.get("findings") or []):
        out.append({"id": f"finding-{i}", "panel": f["panel"]})
    for section in ("act", "explore"):
        for i, p in enumerate((view.get("sections") or {}).get(section) or []):
            if p.get("renderer") != "table":
                out.append({"id": f"{section}-{i}", "panel": p})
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


def html(view: dict, *, design: str, survey_name: str, maps: dict[str, dict]) -> str:
    if design not in designs.DESIGNS:
        raise ValueError(f"Unknown design {design!r}.")
    d = designs.DESIGNS[design]
    folder = designs.TEMPLATES_DIR / "designs" / design
    charts = _charts(view)
    by_panel = {c["panel"]["key"]: c["id"] for c in charts}
    payload = {"view": view, "charts": charts, "maps": maps, "palette": list(d.palette)}
    return _env().get_template("report.html").render(
        view=view, design=d, survey_name=survey_name, indicator_label=_indicator_label(view), base=BASE, payload=payload,
        chart_id=lambda panel: by_panel.get(panel["key"]),
        tokens=_read(folder / "tokens.css"), base_css=_read(designs.TEMPLATES_DIR / "base.css"),
        page_art="data:image/svg+xml;base64," + base64.b64encode((folder / "page.svg").read_bytes()).decode(),
        cover_art=_read(folder / "cover.svg"), back_art=_read(folder / "back.svg"),
        cover_logo=designs.logo_file(d.logo), back_logo=designs.logo_file("normal"))
