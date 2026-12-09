"""The four report designs (Sambodhi's summary report templates).

A design brings colour tokens (`templates/designs/<key>/tokens.css`) and art
(`cover.svg` coloured front cover, `back.svg` white back cover, `page.svg`
the inner pages' decoration, built by `scripts/build_report_designs.py`). The
layout itself is shared (`templates/report.html`, `base.css`). Fonts and chart
libraries are vendored in `templates/assets/` so printing never goes online.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
ASSETS_DIR = TEMPLATES_DIR / "assets"


@dataclass(frozen=True)
class Design:
    key: str
    label: str
    swatches: tuple[str, str, str, str]
    palette: tuple[str, ...]   # series colours where a chart option sets none (Apex.colors)
    logo: str                  # "reversed" on a dark cover, else "normal"


DESIGNS: dict[str, Design] = {d.key: d for d in (
    Design("radial_tiles", "Radial Tiles", ("#26327D", "#2E6CB0", "#69BDD7", "#A53334"),
           ("#2E6CB0", "#26327D", "#69BDD7", "#A53334", "#518CD5", "#BFE3EF"), "reversed"),
    Design("triangles", "Triangles", ("#26327D", "#364E9E", "#C95885", "#E7A8C2"),
           ("#364E9E", "#C95885", "#26327D", "#E7A8C2", "#518CD5", "#F6D9E5"), "reversed"),
    Design("mosaic", "Mosaic", ("#26327D", "#2E6CB0", "#69BDD7", "#BFE3EF"),
           ("#2E6CB0", "#26327D", "#69BDD7", "#518CD5", "#8FD0E4", "#BFE3EF"), "reversed"),
    Design("blocks", "Blocks", ("#26327D", "#A53334", "#69BDD7", "#F2C9D9"),
           ("#26327D", "#A53334", "#69BDD7", "#C95885", "#2E6CB0", "#F2C9D9"), "normal"),
)}
DEFAULT = "blocks"


# Pictures of each design for the picker (`preview-<which>.png` beside its art), made by
# scripts/build_design_previews.py: the coloured cover and the first inside page.
PREVIEWS = ("cover", "page")


def preview_path(key: str, which: str) -> Path | None:
    """A design's preview picture, or None for an unknown design/picture or a file not built yet."""
    if key not in DESIGNS or which not in PREVIEWS:
        return None
    path = TEMPLATES_DIR / "designs" / key / f"preview-{which}.png"
    return path if path.is_file() else None


def public() -> list[dict]:
    return [{"key": d.key, "label": d.label, "colours": list(d.swatches)} for d in DESIGNS.values()]


def asset_names() -> set[str]:
    return {p.name for p in ASSETS_DIR.iterdir() if p.is_file()}


def logo_file(variant: str) -> str | None:
    """The Sambodhi logo's asset name for a cover ("normal" / "reversed"), or None
    while the file hasn't been added."""
    prefix = "sambodhi-logo-reversed." if variant == "reversed" else "sambodhi-logo."
    found = sorted(n for n in asset_names() if n.startswith(prefix))
    return found[0] if found else None
