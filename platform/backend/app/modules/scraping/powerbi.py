"""Power BI "publish to web" reports embedded in a page (app.powerbi.com/view?r=…).

The report draws its visuals itself; their data comes from POST
`…/public/reports/querydata` replies (labelled text/plain, but JSON). Each query
in a request belongs to one visual (`ApplicationContext.Sources[0].VisualId`),
and its result is a compressed "DSR":

- `descriptor.Select`: the visual's columns: `Value` (G0 = a grouping column,
  M0 = a measure, A0 = a measure's total) and `Name` ("Sum(Staff.MBBS)");
- `dsr.DS[0].PH`: lists of rows (`DM0`, `DM1`, …). A row may carry `S`, the
  schema for itself and the rows after it; values either by name ("G0": …) or
  as `C`, the row's values in schema order with two bit masks leaving some out:
  `R` (bit i: column i repeats the row before) and `Ø` (bit i: column i is
  empty). A column with `DN` holds positions in `ValueDicts[DN]` (text values
  sent once);
- a matrix (rows × columns) puts each row's cells in `X`, the column headers in
  `SH` (`DM2` rows); a cell's `I` is its column position (else the next one),
  `R` repeats the cell before, and a last cell with an `A` value is the row
  total. Each cell becomes one row (row group, column group, value), and a row
  whose cells don't add up to its total drops the visual: never a wrong guess.

One table per visual, named by its columns ("District", "MBBS", "Count of
ANM"). Single-number cards go together in one one-row table, `(figures)`.
`IC: false` means Power BI sent only the first rows (the report fetches more
when scrolled); such a table says so in its title and signals.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

import pandas as pd

from app.modules.scraping.items import TableItem

FIGURES = "(figures)"
MAX_TITLE_COLUMNS = 4
_HOSTS = ("powerbi.com", "analysis.windows.net")
_NOISE_HOSTS = ("js.monitor.azure.com",)  # Power BI's telemetry settings
_AGGREGATES = {"sum": "", "avg": "Average ", "average": "Average ", "count": "Count of ",
               "countnonnull": "Count of ", "distinctcount": "Distinct count of ", "min": "Min ",
               "max": "Max ", "median": "Median "}


class _Unreadable(Exception):
    """A visual whose data doesn't decode cleanly; it is left out."""


def is_data_reply(url: str) -> bool:
    """Power BI's data endpoint, on whichever cluster serves the report."""
    return urlsplit(url or "").path.rstrip("/").endswith("/public/reports/querydata")


def is_powerbi_url(url: str) -> bool:
    """A request of Power BI's viewer: its own JSON is settings, not data."""
    host = (urlsplit(url or "").hostname or "").lower()
    return host.endswith(_HOSTS) or host in _NOISE_HOSTS


def readable(name: str) -> str:
    """"Sum(Staff.MBBS)" -> "MBBS"; "CountNonNull(Staff.ANM)" -> "Count of ANM";
    "Staff.District" -> "District"."""
    text, prefix = str(name or ""), ""
    match = re.match(r"^\s*(\w+)\((.*)\)\s*$", text)
    if match:
        prefix = _AGGREGATES.get(match.group(1).lower(), f"{match.group(1)} of ")
        text = match.group(2)
    return (prefix + text.rpartition(".")[2]).strip() or str(name)


def _value(raw, column: dict, dicts: dict):
    if column.get("DN") and isinstance(raw, int):
        pool = dicts.get(column["DN"])
        if pool is None or not 0 <= raw < len(pool):
            raise _Unreadable
        return pool[raw]
    if column.get("T") == 7 and isinstance(raw, (int, float)):  # a date, in ms since 1970
        return datetime.fromtimestamp(raw / 1000, tz=timezone.utc).date().isoformat()
    return raw


def _decode(row: dict, schema: list, previous: dict, dicts: dict) -> dict:
    """One row's values by column name (G0, M0, A0, …)."""
    values = {}
    if "C" in row:
        repeat, empty = int(row.get("R") or 0), int(row.get("Ø") or 0)
        given = iter(row["C"])
        for i, column in enumerate(schema):
            name = column["N"]
            if repeat >> i & 1:
                if name not in previous:
                    raise _Unreadable
                values[name] = previous[name]
            elif empty >> i & 1:
                values[name] = None
            else:
                try:
                    values[name] = _value(next(given), column, dicts)
                except StopIteration:
                    raise _Unreadable from None
        if next(given, _END) is not _END:
            raise _Unreadable  # more values than columns: misread
        return values
    by_name = {c["N"]: c for c in schema}
    for name, raw in row.items():  # values given by name (the schema may be an earlier row's)
        if _COLUMN.match(name):
            values[name] = _value(raw, by_name.get(name, {}), dicts)
    repeat = int(row.get("R") or 0)
    for i, column in enumerate(schema):
        if repeat >> i & 1 and column["N"] not in values:
            if column["N"] not in previous:
                raise _Unreadable
            values[column["N"]] = previous[column["N"]]
    return values


_END = object()
_COLUMN = re.compile(r"^[GMA]\d+$")


def _headers(ds: dict, dicts: dict) -> list[dict]:
    """A matrix's column headers, in order (each {G1: "AYUSH"})."""
    out = []
    for block in ds.get("SH") or []:
        for key, rows in block.items():
            if key.startswith("DM"):
                out += _rows(rows, dicts, None, {}, {})
    return out


def _rows(rows: list, dicts: dict, headers: list | None, inherited: dict, cell_state: dict) -> list[dict]:
    out, schema, previous = [], [], {}
    for row in rows:
        if "S" in row:
            schema = row["S"]
        values = _decode(row, schema, previous, dicts)
        previous = values
        base = {**inherited, **values}
        children = [r for child in row.get("M") or [] for k, r in child.items() if k.startswith("DM")]
        if "X" in row:
            out += _cells(row["X"], dicts, headers or [], base, cell_state)
        elif children:
            for child in children:
                out += _rows(child, dicts, headers, base, cell_state)
        else:
            out.append(base)
    return out


def _cells(cells: list, dicts: dict, headers: list[dict], base: dict, state: dict) -> list[dict]:
    """A matrix row's cells -> one row per cell; checked against the row's total.
    The cell schemas carry on from row to row (`state`)."""
    out, previous, position = [], {}, -1
    totals: dict[str, float] = {}
    for cell in cells:
        # Value cells (M0…) and total cells (A0…) each keep their own schema; a cell
        # giving only "R" uses the schema of the cell before it.
        if "S" in cell:
            kind = "A" if any(c["N"].startswith("A") for c in cell["S"]) else "M"
            state[kind] = cell["S"]
        else:
            named = [k for k in cell if _COLUMN.match(k)]
            kind = named[0][0] if named else state.get("last", "M")
        state["last"] = kind
        position = cell["I"] if "I" in cell else position + 1
        values = _decode(cell, state.get(kind) or [], previous, dicts)
        previous = values or previous  # "R" repeats the cell before, a total too
        sums = {k: v for k, v in values.items() if k.startswith("A")}
        if sums:
            totals.update(sums)
            continue
        if position >= len(headers):
            raise _Unreadable
        out.append({**base, **headers[position], **values})
    for name, total in totals.items():  # A0 is the total of M0
        measure = "M" + name[1:]
        shown = [r.get(measure) for r in out if isinstance(r.get(measure), (int, float))]
        if isinstance(total, (int, float)) and shown and abs(sum(shown) - total) > 1e-6 * max(1, abs(total)):
            raise _Unreadable
    return out


def _frame(result: dict) -> tuple[pd.DataFrame, bool] | None:
    data = (result.get("result") or {}).get("data") or {}
    select = (data.get("descriptor") or {}).get("Select") or []
    sets = (data.get("dsr") or {}).get("DS") or []
    if not select or not sets:
        return None
    ds = sets[0]
    dicts = ds.get("ValueDicts") or {}
    try:
        headers = _headers(ds, dicts)
        rows = []
        for block in ds.get("PH") or []:
            for key, block_rows in block.items():
                if key.startswith("DM"):
                    rows += _rows(block_rows, dicts, headers, {}, {})
    except (_Unreadable, KeyError, TypeError, IndexError):
        return None
    names = {s["Value"]: readable(s.get("Name")) for s in select if s.get("Value")}
    detail = [r for r in rows if any(k[0] in "GM" for k in r)]
    if detail:  # totals rows (A0, A1 only) are the visual's grand total: left out
        rows = [{k: v for k, v in r.items() if k[0] in "GM"} for r in detail]
    present = [s["Value"] for s in select if s.get("Value") and any(s["Value"] in r for r in rows)]
    order = [k for k in present if k.startswith("G")] + [k for k in present if not k.startswith("G")]
    if not rows or not order:
        return None
    df = pd.DataFrame([[r.get(k) for k in order] for r in rows], columns=[names[k] for k in order])
    df = df.loc[:, ~df.columns.duplicated()]
    return df, ds.get("IC") is False


def _visuals(request_body: str | None, count: int) -> list[tuple[str | None, str | None]]:
    """(report id, visual id) per query, in order; (None, None) when unknown."""
    try:
        queries = json.loads(request_body or "")["queries"]
    except (ValueError, KeyError, TypeError):
        return [(None, None)] * count
    out = []
    for query in queries:
        source = ((query.get("ApplicationContext") or {}).get("Sources") or [{}])[0]
        out.append((source.get("ReportId"), source.get("VisualId")))
    return out + [(None, None)] * (count - len(out))


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def tables(url: str, request_body: str | None, body: bytes) -> list[TableItem]:
    """The tables in one querydata reply; [] when it holds none."""
    return read([(url, request_body, body)])


def read(replies: list[tuple[str, str | None, bytes]]) -> list[TableItem]:
    """The tables in a report's querydata replies (url, request body, reply body):
    one per visual (a visual asked again is kept once, as first read), and the
    cards' figures together in one table."""
    out, figures, report, seen = [], {}, None, set()
    for url, request_body, body in replies:
        if not is_data_reply(url):
            continue
        try:
            results = json.loads(body.decode("utf-8-sig")).get("results") or []
        except (UnicodeDecodeError, ValueError, AttributeError):
            continue
        for (report_id, visual), result in zip(_visuals(request_body, len(results)), results):
            report = report or report_id
            decoded = _frame(result)
            if decoded is None:
                continue
            df, partial = decoded
            if len(df) == 1 and all(_is_number(v) for v in df.iloc[0]):
                for column in df.columns:  # a card's figure; the same figure twice is kept once
                    value, name, n = df[column].iloc[0], column, 2
                    while name in figures and figures[name] != value:
                        name, n = f"{column} ({n})", n + 1
                    figures[name] = value
                continue
            if visual is None:
                visual = "|".join(map(str, df.columns))  # no request seen: its columns name it
            if (report_id, visual) in seen:
                continue
            seen.add((report_id, visual))
            shown = ", ".join(map(str, df.columns[:MAX_TITLE_COLUMNS])) + (
                "…" if len(df.columns) > MAX_TITLE_COLUMNS else "")
            title = f"Power BI · {shown}" + (f" (first {len(df)} rows only)" if partial else "")
            out.append(TableItem("rendered_table", title,
                                 {"source": "powerbi", "report": report_id, "visual": visual}, df,
                                 extra_signals={"partial_rows": True} if partial else None))
    if figures:
        out.append(TableItem("rendered_table", f"Power BI · figures: {', '.join(figures)}"[:200],
                             {"source": "powerbi", "report": report, "visual": FIGURES},
                             pd.DataFrame([figures])))
    return out
