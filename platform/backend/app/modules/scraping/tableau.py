"""Tableau dashboards (Tableau Public or any Tableau Server) embedded in a page.

Tableau draws its charts on a canvas, so the page has no tables, and its data
does not come as plain JSON: the viewer's "bootstrapSession" reply (and the
replies to its later commands) hold one or more JSON parts, each written as
`<length>;<json>`. In there:

- a data dictionary: every value of the dashboard, listed once per data type
  (`dataSegments` -> `dataColumns` -> {dataType, dataValues});
- each worksheet (chart) of the dashboard (`genVizDataPresModel`): its columns
  with their captions, and per column the positions of its values in the
  dictionary (`valueIndices`, or `aliasIndices` for display names; a negative
  alias points into the text values: -1 = the first).

Each worksheet becomes one table, its columns named by Tableau's readable
captions ("No. of Test", "% of Total No. of Test"). Worksheets holding a single
number (dashboard cards) are put together in one one-row table, `(figures)`.
A worksheet whose positions don't fit the dictionary, or whose columns differ
in length, is left out rather than guessed. Only what the dashboard shows when
it opens is read: values behind its own filters need those filters clicked.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from urllib.parse import unquote, urlsplit

import pandas as pd

from app.modules.scraping.items import TableItem

# .../vizql/[t/<site>/]w/<workbook>/v/<view>/bootstrapSession/sessions/<id>
# .../vizql/[t/<site>/]w/<workbook>/v/<view>/sessions/<id>/commands/...
_DATA_PATH = re.compile(
    r"/vizql/(?:t/[^/]+/)?w/(?P<workbook>[^/]+)/v/(?P<view>[^/]+)/"
    r"(?:bootstrapSession/sessions/|sessions/[^/]+/commands/)")
FIGURES = "(figures)"
NULL = "%null%"
MAX_TITLE_COLUMNS = 4


def is_data_reply(url: str) -> bool:
    return bool(_DATA_PATH.search(urlsplit(url or "").path))


def is_tableau_url(url: str) -> bool:
    """Any request of Tableau's viewer (its own JSON is layout, not data)."""
    path = urlsplit(url or "").path
    return path.startswith(("/vizql/", "/vizportal/")) or "/vizql/" in path


def split_reply(body: bytes) -> list:
    """The JSON parts of a `<length>;<json>...` reply (or of a plain JSON one)."""
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        return []
    parts, pos = [], 0
    while pos < len(text):
        match = re.match(r"\s*(\d+);", text[pos:])
        if not match:
            break
        start = pos + match.end()
        end = start + int(match.group(1))
        try:
            parts.append(json.loads(text[start:end]))
        except ValueError:
            return []
        pos = end
    if not parts:
        try:
            parts = [json.loads(text)]
        except ValueError:
            return []
    return parts


def _walk(obj, key: str):
    """Every value stored under `key`, anywhere."""
    stack = [obj]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            for k, v in item.items():
                if k == key:
                    yield v
                stack.append(v)
        elif isinstance(item, list):
            stack.extend(item)


def _dictionary(parts: list) -> dict[str, list]:
    values: dict[str, list] = {}
    for segments in _walk(parts, "dataSegments"):
        if not isinstance(segments, dict):
            continue
        for _, segment in sorted(segments.items(), key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else 0):
            for column in segment.get("dataColumns") or []:
                values.setdefault(column.get("dataType"), []).extend(column.get("dataValues") or [])
    return values


def _worksheets(parts: list) -> dict[str, dict]:
    """{sheet name: its genVizDataPresModel}."""
    out: dict[str, dict] = {}
    for mapping in _walk(parts, "presModelMap"):
        if not isinstance(mapping, dict):
            continue
        for name, holder in mapping.items():
            viz = ((holder or {}).get("presModelHolder") or {}).get("genVizDataPresModel") \
                if isinstance(holder, dict) else None
            if viz and viz.get("paneColumnsData"):
                out[str(name)] = viz
    return out


def _value(values: dict[str, list], dtype: str, index: int):
    pool = values["cstring"] if index < 0 else values[dtype]
    value = pool[-index - 1] if index < 0 else pool[index]  # IndexError -> sheet dropped
    return None if value == NULL else value


def _sheet_frame(viz: dict, values: dict[str, list]) -> pd.DataFrame | None:
    data = viz["paneColumnsData"]
    panes = data.get("paneColumnsList") or []
    columns: dict[str, list] = {}
    try:
        for col in data.get("vizDataColumns") or []:
            caption = col.get("userFriendlyFieldCaption") or col.get("fieldCaption")
            if not caption or not col.get("dataType"):
                continue  # Tableau's own row ids
            out = []
            for pane, index in zip(col.get("paneIndices") or [], col.get("columnIndices") or []):
                cell = panes[pane]["vizPaneColumns"][index]
                positions = cell.get("aliasIndices") or cell.get("valueIndices") or []
                out += [_value(values, col["dataType"], i) for i in positions]
            name, n = caption, 2
            while name in columns:
                name, n = f"{caption} ({n})", n + 1
            columns[name] = out
    except (IndexError, KeyError, TypeError):
        return None
    if not columns:
        return None
    lengths = Counter(len(v) for v in columns.values())
    if len(lengths) > 1:
        return None  # columns that don't line up: never guess which rows belong together
    return pd.DataFrame(columns)


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def tables(url: str, body: bytes) -> list[TableItem]:
    """The tables in one Tableau data reply; [] when it holds none."""
    found = _DATA_PATH.search(urlsplit(url or "").path)
    if not found:
        return []
    parts = split_reply(body)
    values = _dictionary(parts)
    if not values:
        return []
    workbook, view = unquote(found.group("workbook")), unquote(found.group("view"))
    base = {"source": "tableau", "host": urlsplit(url).hostname or "", "workbook": workbook, "view": view}
    out, figures = [], {}
    for sheet, viz in _worksheets(parts).items():
        df = _sheet_frame(viz, values)
        if df is None or df.empty or df.isna().all().all():
            continue
        numeric = [c for c in df.columns if df[c].map(_is_number).any()]
        if len(df) == 1 and not numeric:
            continue  # a chart caption ("Trend"), not data
        if len(df) == 1 and len(numeric) == len(df.columns):
            for column in df.columns:  # a dashboard card's figure
                name, n = column, 2
                while name in figures:
                    name, n = f"{column} ({n})", n + 1
                figures[name] = df[column].iloc[0]
            continue
        shown = ", ".join(map(str, df.columns[:MAX_TITLE_COLUMNS])) + ("…" if len(df.columns) > MAX_TITLE_COLUMNS else "")
        out.append(TableItem("rendered_table", f"Tableau {view} · {shown}", {**base, "sheet": sheet}, df))
    if figures:
        out.append(TableItem("rendered_table", f"Tableau {view} · figures: {', '.join(figures)}"[:200],
                             {**base, "sheet": FIGURES}, pd.DataFrame([figures])))
    return out
