"""Build the report designs' art from Sambodhi's HTML templates.

    venv/bin/python scripts/build_report_designs.py [path/to/Sambodhi_Summary_Report_HTML]

For each option it writes `app/modules/dashboard_report/templates/designs/<key>/`:
`cover.svg` (the coloured front cover's art on its background colour),
`back.svg` (the white back cover's art) and `page.svg` (the inner pages'
decoration: top bar / corner art / side strip), all 794 x 1123 (A4 at 96 dpi).
Logo, QR and placeholder boxes are not copied. `tokens.css` is written by hand.

It also makes `templates/assets/sambodhi-logo-reversed.<svg|png>` (white
letters, red ring kept, for the dark covers) from `sambodhi-logo.<svg|png>`
when the reversed copy doesn't exist yet.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
OUT = BACKEND / "app" / "modules" / "dashboard_report" / "templates" / "designs"
OPTIONS = {"radial_tiles": "Option1_RadialTiles", "triangles": "Option2_Triangles",
           "mosaic": "Option3_Mosaic", "blocks": "Option4_Blocks"}
W, H = 794, 1123

_SVG = re.compile(r'<svg aria-hidden="true" width="([\d.]+)" height="([\d.]+)" viewBox="([^"]+)" '
                  r'style="([^"]*)">(.*?)</svg>', re.S)
_BAR = re.compile(r'<div aria-hidden="true" style="position: absolute; left: 0; (top|bottom): 0; '
                  r'width: 794px; height: (\d+)px; display: flex">(.*?)</div></div>', re.S)
_SEG = re.compile(r'<div style="(?:width: ([\d.]+)%|flex: 1); background: (#[0-9A-Fa-f]{6})">')
_BG = re.compile(r'width: 794px; height: 1123px;[^"]*?background: (#[0-9A-Fa-f]{6})')


def _px(style: str, name: str) -> float | None:
    m = re.search(rf"(?:^|;)\s*{name}:\s*([\d.]+)px", style)
    return float(m.group(1)) if m else None


def _nested(m: re.Match) -> str:
    """One template <svg> placed on the full page."""
    w, h, box, style, body = m.groups()
    w, h = float(w), float(h)
    left, right, top, bottom = (_px(style, k) for k in ("left", "right", "top", "bottom"))
    x = left if left is not None else (W - right - w if right is not None else 0)
    y = top if top is not None else (H - bottom - h if bottom is not None else 0)
    return f'<svg x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" viewBox="{box}">{body}</svg>'


def _bars(html: str) -> str:
    out = []
    for edge, height, inner in _BAR.findall(html):
        segs = _SEG.findall(inner + "</div>")
        flex = [s for s in segs if not s[0]]
        x = 0.0
        y = 0 if edge == "top" else H - int(height)
        for width, colour in segs:
            w = W * float(width) / 100 if width else W / len(flex)
            out.append(f'<rect x="{x:.2f}" y="{y}" width="{w + 0.5:.2f}" height="{height}" fill="{colour}"/>')
            x += w
    return "".join(out)


def _page(html: str, background: str | None = None) -> str:
    body = html.split("<body>", 1)[1]
    parts = [f'<rect width="{W}" height="{H}" fill="{background}"/>'] if background else []
    parts.append(_bars(body))
    parts += [_nested(m) for m in _SVG.finditer(body)]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
            f'viewBox="0 0 {W} {H}">{"".join(parts)}</svg>\n')


ASSETS = OUT.parent / "assets"


def _is_dark(r: int, g: int, b: int) -> bool:
    return max(r, g, b) < 90 and max(r, g, b) - min(r, g, b) < 40   # black / near-black, not the red


def reverse_logo() -> None:
    for ext in ("svg", "png"):
        src, dst = ASSETS / f"sambodhi-logo.{ext}", ASSETS / f"sambodhi-logo-reversed.{ext}"
        if not src.exists() or dst.exists():
            continue
        if ext == "svg":
            def white(m: re.Match) -> str:
                h = m.group(2).lstrip("#")
                h = "".join(c * 2 for c in h) if len(h) == 3 else h
                r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
                return f"{m.group(1)}#FFFFFF" if _is_dark(r, g, b) else m.group(0)
            text = re.sub(r"((?:fill|stroke)[=:]\s*\"?)(#[0-9A-Fa-f]{3,6})\b", white, src.read_text())
            dst.write_text(text)
        else:
            from PIL import Image
            img = Image.open(src).convert("RGBA")
            img.putdata([(255, 255, 255, a) if _is_dark(r, g, b) else (r, g, b, a)
                         for r, g, b, a in img.getdata()])
            img.save(dst)
        print("written", dst.name)


def build(src: Path) -> None:
    for key, folder in OPTIONS.items():
        pages = src / folder / "pages"
        out = OUT / key
        out.mkdir(parents=True, exist_ok=True)
        cover = (pages / "02_FrontCover_Colour.html").read_text()
        (out / "cover.svg").write_text(_page(cover, _BG.search(cover).group(1)))
        (out / "back.svg").write_text(_page((pages / "07_BackCover_White.html").read_text()))
        (out / "page.svg").write_text(_page((pages / "03_Page1_AtAGlance.html").read_text()))
        print(key, "written")
    reverse_logo()


if __name__ == "__main__":
    build(Path(sys.argv[1]) if len(sys.argv) > 1 else BACKEND / "Sambodhi_Summary_Report_HTML")
