"""A state report as a PDF: cards, key insights, then charts and tables.

Laid out like the nimbli Public Sector Dashboard: the cards row on top, the
"Insights / decision support" bullets under it, then trend, state vs India,
per-place bars, biggest movers and the per-place table. Charts are drawn with
matplotlib's object API (no pyplot), which is safe from worker threads.

Text uses DejaVu Sans (shipped with matplotlib) so ▲ ▼ – and every place name
render; reportlab's built-in Helvetica can't.
"""
from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path
from xml.sax.saxutils import escape

import matplotlib
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from reportlab.graphics.shapes import Drawing, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

from app.modules.merging import figure_kinds

from app.modules.dashboard_report import fmt

NAVY = "#14284b"
INDIGO = "#5361a6"
INDIGO_LIGHT = "#bcc3e6"
GREEN = "#2f9e44"
RED = "#d9480f"
AMBER = "#e8a317"
GREY = "#6b7280"
LINE = "#d8dce6"
PANEL = "#f5f6fa"
KIND_STYLE = {  # insight kind -> (symbol, colour)
    "info": ("i", INDIGO), "warn": ("!", AMBER), "up": ("▲", GREEN), "down": ("▼", RED), "note": ("•", GREY),
}
PAGE_W, PAGE_H = A4
MARGIN = 0.5 * inch
WIDTH = PAGE_W - 2 * MARGIN
MAX_BARS = 40
MAX_TABLE_ROWS = 120


@lru_cache(maxsize=1)
def _font() -> str:
    folder = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
    try:
        pdfmetrics.registerFont(TTFont("DejaVu", str(folder / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("DejaVu-Bold", str(folder / "DejaVuSans-Bold.ttf")))
        pdfmetrics.registerFontFamily("DejaVu", normal="DejaVu", bold="DejaVu-Bold")
        return "DejaVu"
    except Exception:  # noqa: BLE001 - fall back to Helvetica rather than fail the report
        return "Helvetica"


def _styles() -> dict[str, ParagraphStyle]:
    font = _font()
    bold = "DejaVu-Bold" if font == "DejaVu" else "Helvetica-Bold"
    base = ParagraphStyle("base", fontName=font, fontSize=8.5, leading=11, alignment=TA_LEFT)
    return {
        "base": base,
        "small": ParagraphStyle("small", parent=base, fontSize=7, leading=9, textColor=colors.HexColor(GREY)),
        "cell": ParagraphStyle("cell", parent=base, fontSize=7, leading=8.5),
        "cellb": ParagraphStyle("cellb", parent=base, fontName=bold, fontSize=7, leading=8.5),
        "label": ParagraphStyle("label", parent=base, fontName=bold, fontSize=7.5, leading=9.5),
        "value": ParagraphStyle("value", parent=base, fontName=bold, fontSize=15, leading=18,
                                textColor=colors.HexColor(NAVY)),
        "h2": ParagraphStyle("h2", parent=base, fontName=bold, fontSize=9, leading=12,
                             textColor=colors.HexColor(NAVY), spaceBefore=10, spaceAfter=4),
        "title": ParagraphStyle("title", parent=base, fontName=bold, fontSize=15, leading=19,
                                textColor=colors.white),
        "subtitle": ParagraphStyle("subtitle", parent=base, fontSize=8, leading=10,
                                   textColor=colors.HexColor("#dfe4f2")),
        "marker": ParagraphStyle("marker", parent=base, fontName=bold, fontSize=7.5, leading=9,
                                 textColor=colors.white, alignment=1),
    }


def short_label(label: str) -> str:
    """'<table> · <figure>' -> '<figure>' for narrow table headings."""
    return label.rpartition(" · ")[2] or label


def _p(text, style) -> Paragraph:
    return Paragraph(escape(str(text)), style)


def _png(fig: Figure, width: float, height: float) -> Image:
    buffer = io.BytesIO()
    FigureCanvasAgg(fig)
    fig.savefig(buffer, format="png", dpi=160, bbox_inches="tight")
    buffer.seek(0)
    return Image(buffer, width=width, height=height)


def _axes(width_in: float, height_in: float):
    fig = Figure(figsize=(width_in, height_in))
    ax = fig.add_subplot(111)
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color(LINE)
    ax.tick_params(labelsize=7, colors="#374151")
    ax.grid(axis="both", color="#eef0f5", linewidth=0.6)
    ax.set_axisbelow(True)
    return fig, ax


# --- sections ---------------------------------------------------------------

def _header(summary: dict, s: dict) -> Table:
    scope = summary["scope"]
    kind = "STATE REPORT" if scope["type"] == "state" else "NATIONAL REPORT"
    sub = f"{summary['period']['label']}  ·  Survey {summary['survey_id']}  ·  Sources: " \
          f"{', '.join(summary['meta']['sources'])}"
    table = Table([[_p(f"{kind} · {scope['name']}", s["title"])], [_p(sub, s["subtitle"])]], colWidths=[WIDTH])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(NAVY)),
        ("LEFTPADDING", (0, 0), (-1, -1), 12), ("TOPPADDING", (0, 0), (-1, 0), 10),
        ("BOTTOMPADDING", (0, -1), (-1, -1), 10),
    ]))
    return table


def _spark(points: list[dict], colour: str) -> Image | None:
    values = [p["value"] for p in points if not fmt.missing(p["value"])]
    if len(values) < 2:
        return None
    fig = Figure(figsize=(1.6, 0.32))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.plot(range(len(values)), values, color=colour, linewidth=1.2)
    ax.fill_between(range(len(values)), values, min(values), color=colour, alpha=0.12)
    ax.axis("off")
    return _png(fig, 1.45 * inch, 0.28 * inch)


def _card(card: dict, summary: dict, s: dict) -> list:
    verdict = card.get("verdict")
    colour = {"better": GREEN, "worse": RED}.get(verdict, INDIGO)
    rows = [_p(f"● {card.get('domain') or card['group']}", s["small"]), _p(card["label"], s["label"]),
            _p(card["value_text"], s["value"])]
    if card["unit"] not in ("%", ""):
        rows.append(_p(card["unit"], s["small"]))
    if card.get("fixed_reference"):
        rows.append(_p("Fixed reference (does not vary by period)", s["small"]))
    elif card.get("change_text"):
        shown = round(card["change"] or 0, 1)
        arrow = "▲" if shown > 0 else "▼" if shown < 0 else "■"
        rows.append(Paragraph(f"<font color='{colour}'>{arrow} {escape(card['change_text'])}</font>"
                              f"<font color='{GREY}'> vs {escape(summary.get('previous_label') or 'previous')}</font>",
                              s["small"]))
    else:
        rows.append(_p("No earlier value to compare", s["small"]))
    if summary["scope"]["type"] == "state" and not fmt.missing(card.get("india")):
        rows.append(_p(f"India: {fmt.value(card['india'], card['unit'], short=True)}", s["small"]))
    spark = _spark(card.get("spark") or [], colour)
    if spark is not None:
        rows.append(spark)
    return rows


def _cards(summary: dict, s: dict) -> Table | None:
    cards = summary["cards"]
    if not cards:
        return None
    per_row = len(cards) if len(cards) <= 4 else 3 if len(cards) <= 6 else 4
    cells = [_card(c, summary, s) for c in cards]
    while len(cells) % per_row:
        cells.append("")
    grid = [cells[i:i + per_row] for i in range(0, len(cells), per_row)]
    table = Table(grid, colWidths=[WIDTH / per_row] * per_row)
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 7),
             ("RIGHTPADDING", (0, 0), (-1, -1), 5), ("TOPPADDING", (0, 0), (-1, -1), 6),
             ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]
    for r, row in enumerate(grid):
        for c, cell in enumerate(row):
            if cell != "":
                style += [("BOX", (c, r), (c, r), 0.6, colors.HexColor(LINE)),
                          ("BACKGROUND", (c, r), (c, r), colors.white)]
    table.setStyle(TableStyle(style))
    return table


def _insights(summary: dict, s: dict) -> list:
    items = summary.get("insights") or []
    if not items:
        return []
    rows, style = [], [("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 3),
                       ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("LEFTPADDING", (1, 0), (1, -1), 6)]
    for i, item in enumerate(items):
        symbol, colour = KIND_STYLE.get(item["kind"], KIND_STYLE["info"])
        rows.append([_p(symbol, s["marker"]), _p(item["text"], s["base"])])
        style += [("BACKGROUND", (0, i), (0, i), colors.HexColor(colour)),
                  ("BACKGROUND", (1, i), (1, i), colors.HexColor(PANEL)),
                  ("LINEBELOW", (0, i), (-1, i), 0.6, colors.white)]
    table = Table(rows, colWidths=[0.22 * inch, WIDTH - 0.22 * inch])
    table.setStyle(TableStyle(style))
    return [_p("KEY INSIGHTS / DECISION SUPPORT", s["h2"]), table]


def _trend(summary: dict, s: dict) -> list:
    series = [x for x in summary.get("trend") or [] if any(not fmt.missing(p["value"]) for p in x["points"])]
    points = sum(len(x["points"]) for x in series)
    if not series or points < 2:
        return []
    h = summary["headline"]
    fig, ax = _axes(7.4, 2.3)
    palette = [INDIGO, "#e8590c", GREEN, "#7048e8"]
    labels = list(dict.fromkeys(p["label"] for x in series for p in x["points"]))
    for i, x in enumerate(series):
        xs = [labels.index(p["label"]) for p in x["points"] if not fmt.missing(p["value"])]
        ys = [p["value"] for p in x["points"] if not fmt.missing(p["value"])]
        ax.plot(xs, ys, marker="o", markersize=3.5, linewidth=1.6, color=palette[i % len(palette)], label=x["label"])
    ax.set_xticks(range(len(labels)), labels)
    if len(series) > 1:
        ax.legend(fontsize=7, frameon=False, loc="upper center", ncols=len(series), bbox_to_anchor=(0.5, 1.15))
    if h["unit"]:
        ax.set_ylabel(h["unit"], fontsize=7)
    if len(series) > 1:
        note = "Year-to-date values: each line is one year, cumulative from April."
    elif summary["period"].get("period"):
        note = "Year on year, same period each year. The earlier year is HMIS's own previous-year figure " \
               "when that year wasn't fetched."
    else:
        note = "One value per year."
    return [KeepTogether([_p(f"TREND · {h['label'].upper()}", s["h2"]), _png(fig, WIDTH, WIDTH * 2.3 / 7.4),
                          _p(note, s["small"])])]


def _comparison(summary: dict, s: dict) -> list:
    rows = [r for r in summary.get("comparison") or [] if not (fmt.missing(r["value"]) and fmt.missing(r["india"]))]
    if not rows:
        return []
    name = summary["scope"]["name"]
    data = [[_p("Indicator", s["cellb"]), _p(name, s["cellb"]), _p("India", s["cellb"]),
             _p("Gap / share", s["cellb"])]]
    for r in rows:
        gap = None if fmt.missing(r["value"]) or fmt.missing(r["india"]) else r["value"] - r["india"]
        if gap is None or not r["india"]:
            gap_text = fmt.MISSING
        elif r.get("kind") == "count":
            gap_text = f"{r['value'] / r['india'] * 100:.1f}% of India"
        elif r["unit"] == "%":
            gap_text = f"{gap:+.1f} pts"
        else:
            gap_text = f"{gap / r['india'] * 100:+.1f}%"
        data.append([_p(r["label"], s["cell"]), _p(fmt.value(r["value"], r["unit"], short=True), s["cell"]),
                     _p(fmt.value(r["india"], r["unit"], short=True), s["cell"]), _p(gap_text, s["cell"])])
    table = Table(data, colWidths=[WIDTH * 0.46, WIDTH * 0.18, WIDTH * 0.18, WIDTH * 0.18], repeatRows=1)
    table.setStyle(_table_style())
    rank = summary["headline"].get("rank")
    extra = [Spacer(1, 4), _p(f"On {summary['headline']['label']}, {name} ranks {rank['rank']} of {rank['of']} states.",
                s["small"])] if rank else []
    return [_p(f"{name.upper()} VS INDIA", s["h2"]), table, *extra]


def _bars(summary: dict, s: dict) -> list:
    h = summary["headline"]
    groups = [g for g in summary["groups"] if not fmt.missing(g["value"])]
    if len(groups) < 2:
        return []
    level = summary["scope"]["sub_level"]
    shown, note = groups, ""
    if len(groups) > MAX_BARS:
        half = MAX_BARS // 2
        shown = groups[:half] + groups[-half:]
        note = f"Showing the top {half} and bottom {half} of {len(groups)} {level}s; all are in the table below."
    height = max(1.6, 0.17 * len(shown) + 0.5)
    fig, ax = _axes(7.4, height)
    names = [g["name"][:28] for g in shown][::-1]
    values = [g["value"] for g in shown][::-1]
    ax.barh(range(len(values)), values, color=INDIGO, height=0.65)
    ax.set_yticks(range(len(names)), names, fontsize=6.5)
    ax.grid(axis="y", visible=False)
    if not fmt.missing(h.get("value")):
        ax.axvline(h["value"], color=NAVY, linestyle="--", linewidth=0.9)
        ax.text(h["value"], len(values) - 0.3, f" {summary['scope']['name']} {fmt.value(h['value'], h['unit'])}",
                fontsize=6.5, color=NAVY, va="bottom")
    for i, v in enumerate(values):
        ax.text(v, i, f" {fmt.value(v, h['unit'])}", fontsize=5.8, va="center", color="#374151")
    ax.margins(x=0.12)
    image = _png(fig, WIDTH, WIDTH * height / 7.4)
    out = [_p(f"{h['label'].upper()} BY {level.upper()}", s["h2"]), image]
    if note:
        out.append(_p(note, s["small"]))
    return [KeepTogether(out)]


def _movers(summary: dict, s: dict) -> list:
    m = summary.get("movers") or {}
    rows = (m.get("up") or []) + list(reversed(m.get("down") or []))
    if not rows:
        return []
    h = summary["headline"]
    kind = "pp" if h["unit"] in ("%", "pp") else "pct"
    height = max(1.2, 0.22 * len(rows) + 0.4)
    fig, ax = _axes(7.4, height)
    names = [r["name"][:28] for r in rows][::-1]
    changes = [r["change"] for r in rows][::-1]
    good = {r["name"] for r in m.get("up") or []}
    colours = [GREEN if n in good else RED for n in [r["name"] for r in rows][::-1]]
    if h["direction"] == "neutral":
        colours = [INDIGO] * len(rows)
    ax.barh(range(len(changes)), changes, color=colours, height=0.6)
    ax.axvline(0, color="#9ca3af", linewidth=0.8)
    ax.set_yticks(range(len(names)), names, fontsize=6.5)
    ax.grid(axis="y", visible=False)
    for i, c in enumerate(changes):
        ax.text(c, i, f" {fmt.change(c, h['unit'], kind)} ", fontsize=6, va="center",
                ha="left" if c >= 0 else "right", color="#374151")
    ax.margins(x=0.18)
    title = "BIGGEST MOVERS" + f" · {h['label'].upper()}"
    note = f"Change vs {summary.get('previous_label') or 'previous'}." + (
        "" if h["direction"] == "neutral" else " Green = improved, red = worsened.")
    return [KeepTogether([_p(title, s["h2"]), _png(fig, WIDTH, WIDTH * height / 7.4), _p(note, s["small"])])]


def _heat_colour(score: float) -> colors.Color:
    """0 → pale, 1 → deep indigo, like nimbli's scoreboard."""
    lo, hi = (0.93, 0.94, 0.98), (0.23, 0.29, 0.61)
    return colors.Color(*[a + (b - a) * score for a, b in zip(lo, hi)])


def _heatmap(summary: dict, s: dict) -> list:
    heat = summary.get("heatmap") or {}
    cols, rows = heat.get("columns") or [], heat.get("rows") or []
    if len(cols) < 2 or len(rows) < 2:
        return []
    level = summary["scope"]["sub_level"]
    white = ParagraphStyle("white", parent=s["cell"], textColor=colors.white)
    head = ParagraphStyle("heathead", parent=s["cellb"], fontSize=6, leading=7.2)
    data = [[_p("#", head), _p(level.title(), head), _p("Score", head)]
            + [_p(short_label(c["label"]), head) for c in cols]]
    style = _table_style()
    style.add("LEFTPADDING", (0, 0), (-1, -1), 3)
    style.add("RIGHTPADDING", (0, 0), (-1, -1), 2)
    shown = rows[:MAX_TABLE_ROWS]
    rank = 0
    for r, row in enumerate(shown, start=1):
        rank += 1 if row["score"] is not None else 0
        line = [_p(rank if row["score"] is not None else "", s["cell"]), _p(row["name"], s["cell"]),
                _p(fmt.MISSING if row["score"] is None else row["score"], s["cell"])]
        for c, (col, cell) in enumerate(zip(cols, row["cells"]), start=3):
            dark = cell["score"] is not None and cell["score"] > 0.55
            line.append(_p(fmt.value(cell["value"], col["unit"], short=True), white if dark else s["cell"]))
            if cell["score"] is not None:
                style.add("BACKGROUND", (c, r), (c, r), _heat_colour(cell["score"]))
        data.append(line)
    rest = WIDTH * 0.73 / len(cols)
    table = Table(data, colWidths=[WIDTH * 0.04, WIDTH * 0.17, WIDTH * 0.06] + [rest] * len(cols), repeatRows=1)
    table.setStyle(style)
    note = (f"Score = average rank across these indicators (100 = best in this selection; for lower-is-better "
            f"figures, lower ranks higher). Darker cells = better; for counts, darker = higher. A {level} needs "
            f"values for at least half the indicators to get a score: {heat.get('ranked', 0)} of {len(rows)} scored.")
    return [_p(f"{level.upper()} HEATMAP · {summary['scope']['name'].upper()}", s["h2"]), table, _p(note, s["small"])]


NO_DATA = "#f3f4f6"
MAP_LABELS_UP_TO = 20  # name + value printed on each area when there are this few
MAP_FLOOR = 0.15  # the lowest value is shaded this far up the ramp, so it never looks like "no data"


def _map_shade(t: float) -> colors.Color:
    return _heat_colour(MAP_FLOOR + (1 - MAP_FLOOR) * t)


def _inside(x: float, half: float, low: float, high: float) -> float:
    """x moved so text `half` wide either side stays within [low, high] where it fits."""
    if high - low <= 2 * half:
        return (low + high) / 2
    return min(max(x, low + half), high - half)


def _heat_map_drawing(summary: dict, index: int, width: float) -> tuple[Drawing, float, float] | None:
    """One indicator on the map: each area shaded by its value (darker = higher)."""
    heat, shape = summary["heatmap"], summary["heatmap"]["map"]
    col = heat["columns"][index]
    value = {r["name"]: r["cells"][index]["value"] for r in heat["rows"]}
    present = [float(v) for v in value.values() if not fmt.missing(v)]
    if len(present) < 2:  # one place alone says nothing on a map
        return None
    lo, hi = min(present), max(present)
    span = (hi - lo) or 1.0
    scale = width / shape["width"]
    height = shape["height"] * scale
    drawing = Drawing(width, height)
    states = shape["level"] == "state"
    for area in shape["areas"]:
        v = value.get(area["name"])
        fill = colors.HexColor(NO_DATA) if fmt.missing(v) else _map_shade((float(v) - lo) / span)
        edge = fill if states else (colors.HexColor("#c4c9d4") if fmt.missing(v) else colors.white)
        for ring in area["rings"]:
            points = []
            for x, y in zip(ring[0::2], ring[1::2]):
                points += [x * scale, height - y * scale]
            drawing.add(Polygon(points, fillColor=fill, strokeColor=edge, strokeWidth=0.4 if states else 0.7))
    if len(shape["areas"]) <= MAP_LABELS_UP_TO:
        # Name and value on a light box, readable on any shade and off the map's edge.
        for area in shape["areas"]:
            v = value.get(area["name"])
            text = fmt.value(v, col["unit"], short=True) if not fmt.missing(v) else "no data"
            half = max(pdfmetrics.stringWidth(area["name"], _font(), 5),
                       pdfmetrics.stringWidth(text, _font(), 5.5)) / 2 + 1.5
            box = area["box"]
            x = _inside(area["label"][0] * scale, half, max(box[0] * scale, 0), min(box[2] * scale, width))
            y = height - area["label"][1] * scale
            drawing.add(Rect(x - half, y - 7.5, 2 * half, 14, rx=1.5, ry=1.5, strokeColor=None,
                             fillColor=colors.Color(1, 1, 1, alpha=0.72)))
            ink = colors.HexColor(NAVY)
            drawing.add(String(x, y + 1, area["name"], fontName=_font(), fontSize=5,
                               textAnchor="middle", fillColor=ink))
            drawing.add(String(x, y - 5.5, text, fontName=_font(), fontSize=5.5, textAnchor="middle", fillColor=ink))
    return drawing, lo, hi


def _map_legend(lo: float, hi: float, unit: str, width: float) -> Drawing:
    legend = Drawing(width, 10)
    steps, bar = 10, 70.0
    left = fmt.value(lo, unit, short=True)
    start = pdfmetrics.stringWidth(left, _font(), 6) + 4
    legend.add(String(0, 2, left, fontName=_font(), fontSize=6, fillColor=colors.HexColor(GREY)))
    for i in range(steps):
        legend.add(Rect(start + i * bar / steps, 1, bar / steps + 0.2, 6, strokeColor=None,
                        fillColor=_map_shade(i / (steps - 1))))
    legend.add(String(start + bar + 4, 2, f"{fmt.value(hi, unit, short=True)}   darker = higher",
                      fontName=_font(), fontSize=6, fillColor=colors.HexColor(GREY)))
    return legend


def _heat_maps(summary: dict, s: dict) -> list:
    """The heatmap's indicators as shaded maps, two side by side."""
    heat = summary.get("heatmap") or {}
    if not heat.get("map") or not heat.get("columns"):
        return []
    level = summary["scope"]["sub_level"]
    cell_w = WIDTH / 2 - 8
    cells = []
    for i, col in enumerate(heat["columns"]):
        drawn = _heat_map_drawing(summary, i, cell_w)
        if drawn is None:
            continue
        drawing, lo, hi = drawn
        title = short_label(col["label"]) + (" (lower is better)" if col["direction"] == "down" else "")
        cells.append([_p(title, s["cellb"]), drawing, _map_legend(lo, hi, col["unit"], cell_w)])
    if not cells:
        return []
    rows = [cells[i:i + 2] + [""] * (2 - len(cells[i:i + 2])) for i in range(0, len(cells), 2)]
    grid = Table(rows, colWidths=[WIDTH / 2] * 2)
    grid.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 6),
                              ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    off = heat.get("off_map") or []
    note = ("Each map shades every " + level + " by its value: darker = higher, grey = no data. "
            "Boundaries: Census 2011 districts (DataMeet, CC BY 2.5 India).")
    if off:
        note += f" Not on the map (no 2011 boundary): {', '.join(off)}."
    return [_p(f"{level.upper()} MAPS · {summary['scope']['name'].upper()}", s["h2"]), grid, _p(note, s["small"])]


def _table_style() -> TableStyle:
    return TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e9ecf5")),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor(LINE)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
    ])


def _table(summary: dict, s: dict) -> list:
    groups = summary["groups"]
    if not groups:
        return []
    h = summary["headline"]
    level = summary["scope"]["sub_level"]
    others = [c for c in summary["cards"] if c["id"] != h["id"]][:4]
    kind = "pp" if h["unit"] in ("%", "pp") else "pct"
    head = ["#", level.title(), short_label(h["label"]), "Previous", "Change"] + [short_label(c["label"]) for c in others]
    data = [[_p(x, s["cellb"]) for x in head]]
    for i, g in enumerate(groups[:MAX_TABLE_ROWS], start=1):
        colour = {"better": GREEN, "worse": RED}.get(g["verdict"], "#111827")
        change = Paragraph(f"<font color='{colour}'>{escape(fmt.change(g['change'], h['unit'], kind))}</font>",
                           s["cell"]) if g["change"] is not None else _p(fmt.MISSING, s["cell"])
        row = [_p(i if not fmt.missing(g["value"]) else "", s["cell"]), _p(g["name"], s["cell"]),
               _p(fmt.value(g["value"], h["unit"]), s["cell"]), _p(fmt.value(g["previous"], h["unit"]), s["cell"]),
               change]
        row += [_p(fmt.value(g["values"].get(c["id"]), c["unit"], short=True), s["cell"]) for c in others]
        data.append(row)
    fixed = [0.04, 0.2, 0.13, 0.1, 0.1]
    rest = (1 - sum(fixed)) / max(len(others), 1)
    widths = [WIDTH * w for w in fixed] + [WIDTH * rest] * len(others)
    if not others:
        widths[1] += WIDTH * (1 - sum(fixed))
    table = Table(data, colWidths=widths, repeatRows=1)
    table.setStyle(_table_style())
    out = [_p(f"{level.upper()} TABLE", s["h2"]), table]
    if len(groups) > MAX_TABLE_ROWS:
        out.append(_p(f"First {MAX_TABLE_ROWS} of {len(groups)} shown.", s["small"]))
    return out


def _about(summary: dict, s: dict) -> list:
    lines = [f"Data sources: {', '.join(summary['meta']['sources'])}, merged for survey {summary['survey_id']}"
             + (f" on {summary['meta']['merged_at']}" if summary["meta"].get("merged_at") else "") + "."]
    if summary["period"].get("period") and summary["period"]["period"] != "MonthUpToMarch":
        lines.append(f"{summary['period']['label']} is year to date: HMIS figures are cumulative from April.")
    if "Census" in summary["meta"]["sources"]:
        lines.append("Census figures are a fixed reference (2011) and do not change by period.")
        lines.append("Literacy rate uses the official Census base: population aged 7 and above.")
    if any(figure_kinds.is_table_group(src) for src in summary["meta"]["sources"]):
        lines.append("Website and uploaded file figures are matched to Census 2011 districts; "
                     "districts created after 2011 are not matched, so their rows are left out "
                     "of district figures.")
    lines.append(f"Generated {summary['meta']['generated_at']}. Every number and sentence in this report is "
                 "computed by fixed rules from the merged data; none is written by AI.")
    return [_p("ABOUT THIS REPORT", s["h2"])] + [_p(t, s["small"]) for t in lines]


def render(summary: dict, notice: str | None = None) -> bytes:
    """`notice`: one line printed first on page 1 (e.g. why the simple layout is used)."""
    s = _styles()
    buffer = io.BytesIO()
    title = f"{summary['scope']['name']} · {summary['period']['label']}"

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(_font(), 7)
        canvas.setFillColor(colors.HexColor(GREY))
        canvas.drawString(MARGIN, 0.3 * inch, f"Nimbli · {title}")
        canvas.drawRightString(PAGE_W - MARGIN, 0.3 * inch, f"Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN,
                            topMargin=MARGIN, bottomMargin=0.6 * inch, title=title, author="Nimbli")
    story = [Paragraph(escape(notice), s["small"]), Spacer(1, 4)] if notice else []
    story += [_header(summary, s), Spacer(1, 8)]
    cards = _cards(summary, s)
    if cards is not None:
        story.append(cards)
    story += _insights(summary, s)
    story += _trend(summary, s)
    story += _comparison(summary, s)
    story += _bars(summary, s)
    story += _movers(summary, s)
    story += _heat_maps(summary, s)
    story += _heatmap(summary, s)
    story += _table(summary, s)
    story += _about(summary, s)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
