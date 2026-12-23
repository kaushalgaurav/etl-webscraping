"""Figures across a sector's files (spec §5.4).

A figure belongs to the sector, not to a file: one value column × one combination of category
values, the same in every file and sheet. `assemble` takes every table read from the sector's
files and decides, by rule:

- a missing period or place, from the sheet name, the title rows or the file name (in that order);
- which tables are only views of another table's numbers (skipped; the long one is kept);
- each figure's identity, name and stable key (a hash of what it is, never of the file);
- which value wins where two files give the same figure, place and period (the newest upload);
- each place's level through the crosswalk (India, state, district, other).
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import pandas as pd

from app.modules.web_warehouse.years import base_year, read_year, year_kind
from app.core.config import settings
from app.modules.sectors import places as place_rules
from app.modules.sectors.reading import GENERIC, ReadTable, _conflicts, tokens

# Sheet names that say nothing about the numbers: a generic measure is qualified by the file instead.
_GENERIC_SHEET = re.compile(r"^(?:sheet|data|table|worksheet|tabelle|feuil)\s*\d*$", re.IGNORECASE)
# A row inside a state's list of districts that is the state's own total.
TOTAL_WORDS = {"total", "grand total", "state total", "all", "all districts", "overall", "state"}
DUPLICATE = ("the same figure, place and year appear more than once in this table with different numbers, "
             "so it could not be read with confidence")
GENERIC_HEADINGS = {"value", "values", "number", "count", "total", "data", "amount", "figure", "figures"}
OVER_WORDS = {"total": "yearly total", "latest": "end of year", "average": "average over the year"}
LAYOUT_RANK = {"long": 0, "wide": 1, "matrix": 2}
_YEAR_TEXT = re.compile(r"(?<!\d)(?:FY\s*)?\d{4}(?:\s*[-–—/]\s*\d{2,4})?(?!\d)", re.IGNORECASE)
MAX_FIGURES = 2_000      # per sector (spec §5.4)
VALUE_COLUMNS = ["figure_key", "place", "period", "start_year", "value", "low", "high", "source"]


@dataclass
class SourceFile:
    name: str
    order: int                     # upload order: higher = newer
    tables: list[ReadTable]


@dataclass
class Assembled:
    tables: list[dict] = field(default_factory=list)
    figures: dict[str, dict] = field(default_factory=dict)
    places: dict[str, dict] = field(default_factory=dict)
    values: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=VALUE_COLUMNS))
    notes: list[str] = field(default_factory=list)


def _norm(text) -> str:
    return " ".join(re.findall(r"[a-z0-9%₹]+", str(text or "").lower()))


def _stem(file: str) -> str:
    return PurePosixPath(file).stem


def period_in(text: str) -> str | None:
    """The first year a piece of text names ("Year switch 2010", "coverage_2019-20")."""
    for m in _YEAR_TEXT.finditer((text or "").replace("_", " ")):
        year = read_year(m.group(0))
        if year:
            return year
    return None


def place_in(text: str) -> str | None:
    """One name the place list knows, longest first ("Kerala coverage" → "Kerala")."""
    words = re.sub(r"[_\-.]+", " ", text or "").split()
    for n in range(min(4, len(words)), 0, -1):
        for i in range(len(words) - n + 1):
            candidate = " ".join(words[i:i + n])
            if len(candidate) > 2 and place_rules.known(candidate):
                return candidate
    return None


def _from_context(table: ReadTable, find) -> tuple[str | None, str | None]:
    for where, text in (("sheet name", table.sheet or ""), ("title", " ".join(table.title_rows)),
                        ("file name", _stem(table.file))):
        found = find(text)
        if found:
            return found, where
    return None, None


def _measure_label(table: ReadTable, measure: str) -> str:
    if _norm(measure) not in GENERIC_HEADINGS and measure != GENERIC:
        return measure
    sheet = table.sheet if table.sheet and not _GENERIC_SHEET.match(table.sheet.strip()) else None
    qualifier = (table.title_rows[0] if table.title_rows else None) or sheet or _stem(table.file)
    return f"{measure} · {qualifier}"


def figure_key(label: str, cats: tuple, unit: str) -> str:
    identity = "|".join([_norm(label), *sorted(f"{_norm(d)}={_norm(v)}" for d, v in cats), unit])
    return hashlib.sha1(identity.encode()).hexdigest()[:16]


def _keys(records: pd.DataFrame) -> pd.Series:
    return pd.Series(list(zip(records["place"].fillna("").str.lower().str.strip(), records["period"].fillna(""),
                              (f"{v:.6g}" for v in records["value"]))), index=records.index)


def _columns_of(records: pd.DataFrame) -> list[set]:
    """The (place, period, value) keys of each value column of a kept table."""
    keys = _keys(records)
    return [set(keys[idx]) for idx in records.groupby("measure").groups.values()]


def _slices_of(records: pd.DataFrame) -> list[set]:
    """The keys of each figure-like slice (value column × categories) of a candidate table."""
    keys = _keys(records)
    groups = records.groupby([records["measure"], records["cats"].map(str)]).groups
    return [set(keys[idx]) for idx in groups.values()]


def _is_view(slices: list[set], columns: list[set]) -> bool:
    """Every slice sits inside one single column of the other table (spec §5.4: the same place,
    period, category and value), so a small table is never "a view" by coincidence of values
    spread over many columns."""
    return all(any(len(s - c) <= 0.01 * len(s) for c in columns) for s in slices if s)


def assemble(files: list[SourceFile]) -> Assembled:
    out = Assembled()
    entries = []
    for f in files:
        for t in f.tables:
            entry = {"file": f.name, "sheet": t.sheet, "name": t.name, "layout": t.layout, "roles": t.roles,
                     "bounds": t.bounds, "units": t.units, "notes": list(t.notes), "records": len(t.records),
                     "used": False, "reason": None, "period_from": None, "place_from": None,
                     "warnings": list(t.warnings), "helped": t.helped}
            records = t.records.copy()
            if t.layout != "none" and len(records):
                if records["period"].isna().all():
                    period, where = _from_context(t, period_in)
                    if period:
                        records["period"], entry["period_from"] = period, where
                    else:
                        entry["warnings"].append("No years were found, so there is no trend and no estimate.")
                else:
                    entry["period_from"] = "table"
                if records["place"].isna().all():
                    place, where = _from_context(t, place_in)
                    records["place"] = place or _stem(t.file)
                    entry["place_from"] = where or "file name (not a known place)"
                    if not place:
                        entry["warnings"].append("No column of places was found, so everything is shown as one place, "
                                                 f"\"{_stem(t.file)}\".")
                else:
                    entry["place_from"] = "table"
            else:
                entry["reason"] = "; ".join(t.notes) or "nothing to read"
            if entry["reason"] is None and _conflicts(records):
                entry["reason"] = DUPLICATE
            elif entry["reason"] is None:            # an exact repeated row is read once
                same = records.assign(_c=records["cats"].map(str))
                records = records.loc[~same.duplicated(["measure", "_c", "place", "parent", "period", "value"])]
            entries.append((entry, t, f, records))
    out.tables = [e for e, *_ in entries]

    # Views of the same numbers: best tables first, each kept table's numbers remembered.
    candidates = [x for x in entries if x[0]["reason"] is None]
    candidates.sort(key=lambda x: (LAYOUT_RANK.get(x[1].layout, 3), -len(x[1].bounds), -len(x[3]), -x[2].order))
    kept, kept_keys = [], []
    cells = 0
    for entry, table, f, records in candidates:
        slices = _slices_of(records)
        holder = next((k for k, cols in zip(kept, kept_keys) if _is_view(slices, cols)), None)
        if holder is not None:
            entry["reason"] = f"a view of {holder[1].name}"
            continue
        if cells + len(records) > settings.upload_max_cells:
            entry["reason"] = f"over the limit of {settings.upload_max_cells:,} values"
            continue
        cells += len(records)
        entry["used"] = True
        kept.append((entry, table, f, records))
        kept_keys.append(_columns_of(records))

    frames = []
    for entry, table, f, records in kept:
        r = records.copy()
        labels = {m: _measure_label(table, m) for m in r["measure"].unique()}
        r["label"] = r["measure"].map(labels)
        r["unit"] = r["measure"].map(lambda m: table.units.get(m, "number"))
        r["over"] = r["measure"].map(lambda m: table.over.get(m))
        r["source"], r["order"], r["table"] = f.name, f.order, table.name
        frames.append(r)
    if not frames:
        return out
    allv = pd.concat(frames, ignore_index=True)
    ident = list(zip(allv["label"], allv["cats"], allv["unit"]))
    keys = {i: figure_key(*i) for i in set(ident)}          # once per figure, not per value
    allv["figure_key"] = [keys[i] for i in ident]

    _place_names(allv, out)
    _figures(allv, out)
    allv = allv[allv["figure_key"].isin(out.figures)]
    allv = _newest_wins(allv, out)
    allv["start_year"] = allv["period"].map(lambda p: int(str(base_year(p))[:4]) if p else None)
    out.values = allv[VALUE_COLUMNS].reset_index(drop=True)
    return out


def _place_names(allv: pd.DataFrame, out: Assembled) -> None:
    pairs = allv[["place", "parent"]].drop_duplicates()
    matched = {}
    for place, parent in pairs.itertuples(index=False):
        has_parent = parent is not None and pd.notna(parent)
        if has_parent and str(place).strip().lower() in TOTAL_WORDS:
            place_text = str(parent)              # a state's own total row among its districts
            m = place_rules.match(place_text)
            if m.level == "other":
                m = place_rules.Place(f"{place} ({parent})", "other")
        else:
            m = place_rules.match(str(place), str(parent) if has_parent else None)
        if m.level == "india":
            name = "India"
        elif m.level == "state":
            name = m.state
        elif m.level == "district":
            name = m.district or str(place)
        elif m.name != str(place):
            name = m.name                         # "Total (Bihar)" when Bihar isn't a known state
        else:
            name = str(place)
        if m.level == "other" and has_parent and m.name == str(place):
            name = f"{place} ({parent})"          # unknown places are told apart by their parent
            m = place_rules.Place(name, "other")
        matched[(place, parent)] = (name, m)
    by_name: dict[str, set] = {}
    for name, m in matched.values():
        by_name.setdefault(name, set()).add((m.level, m.unique_id, m.state_id))
    final = {}
    for key, (name, m) in matched.items():
        if len(by_name[name]) > 1 and m.level == "district":
            name = f"{name} ({m.state})"
        final[key] = name
        entry = out.places.setdefault(name, {"name": name, "level": m.level, "state": m.state,
                                             "state_id": m.state_id, "district_id": m.district_id,
                                             "district": m.district, "unique_id": m.unique_id,
                                             "written": []})
        if str(key[0]) not in entry["written"]:
            entry["written"].append(str(key[0]))
    allv["place"] = [final[(p, q)] for p, q in zip(allv["place"], allv["parent"])]


def _figures(allv: pd.DataFrame, out: Assembled) -> None:
    counts = Counter(allv["figure_key"])
    firsts = allv.drop_duplicates("figure_key").set_index("figure_key")
    order = sorted(counts, key=lambda k: -counts[k])
    left = order[MAX_FIGURES:]
    if left:
        names = ", ".join(_name(firsts.loc[k]) for k in left[:5])
        out.notes.append(f"{len(left)} figures were left out (over the limit of {MAX_FIGURES:,}): {names}"
                         + ("…" if len(left) > 5 else ""))
    kept = set(order[:MAX_FIGURES])
    # Each figure's kinds of year and whether it has any year, from one pass over its distinct periods.
    distinct = allv.loc[allv["figure_key"].isin(kept), ["figure_key", "period"]].drop_duplicates()
    counts = allv.loc[allv["figure_key"].isin(kept)].groupby(["figure_key", allv["period"].map(year_kind)]).size()
    has_year = set(distinct.loc[distinct["period"].notna(), "figure_key"])
    for k in order[:MAX_FIGURES]:
        row = firsts.loc[k]
        kinds = Counter(counts[k].to_dict()) if k in counts.index.get_level_values(0) else Counter()
        out.figures[k] = {"key": k, "name": _name(row), "measure": row["label"], "column": row["measure"],
                          "table": row["table"], "categories": dict(row["cats"]), "unit": row["unit"],
                          "period_kind": kinds.most_common(1)[0][0] if kinds else None,
                          "snapshot": k not in has_year, "over_year": row["over"] or None}


def _name(row) -> str:
    name = " · ".join([*(str(v) for _d, v in row["cats"]), str(row["label"])])
    return f"{name} ({OVER_WORDS[row['over']]})" if row["over"] in OVER_WORDS else name


def _newest_wins(allv: pd.DataFrame, out: Assembled) -> pd.DataFrame:
    # One kind of year per figure (calendar or financial): the other kind is left out.
    kind = allv["figure_key"].map(lambda k: out.figures[k]["period_kind"])
    mixed = allv["period"].notna() & (allv["period"].map(year_kind) != kind)
    if mixed.any():
        for k in allv.loc[mixed, "figure_key"].unique():
            out.notes.append(f"{out.figures[k]['name']}: values for other kinds of year were left out "
                             f"(it mixes calendar and financial years)")
        allv = allv[~mixed]
    allv = allv.assign(_period=allv["period"].fillna(""))
    allv = allv.sort_values(["order"], ascending=False, kind="stable")
    dup = allv.duplicated(["figure_key", "place", "_period"], keep="first")
    losers = allv[dup]
    if len(losers):
        winners = allv[~dup].set_index(["figure_key", "place", "_period"])["source"]
        totals = Counter(allv["source"])
        pairs = Counter((src, winners.loc[(k, p, q)]) for src, k, p, q in
                        zip(losers["source"], losers["figure_key"], losers["place"], losers["_period"]))
        for (loser, winner), n in sorted(pairs.items()):
            if loser == winner:
                out.notes.append(f"{n} values given twice in {loser}: the first table's were kept")
            elif n == totals[loser]:
                out.notes.append(f"All {n:,} values of {loser} are replaced by {winner}")
            else:
                out.notes.append(f"{n:,} of {totals[loser]:,} values of {loser} are replaced by {winner}")
    return allv[~dup].drop(columns="_period")
