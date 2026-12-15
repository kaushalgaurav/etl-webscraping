"""The server's proposal for every Save choice of one table, by rules (spec §6.2).

  propose       the proposal: choices (value, how, evidence), what is still open ("needs"),
                the years found, the merged-cell fill and how many districts match after it
  check_choice  does a value (a rule's or the assistant's) fit the table? evidence text or None
  item_from     the Save item's fields from a proposal's choices

The proposal never changes a number: it only names columns and values that exist in the table.
"""
from __future__ import annotations

import re

import pandas as pd

from app.constants import district_crosswalk
from app.modules.scraping import fill, scoring
from app.modules.web_warehouse import years

YEAR_HEADINGS = "(column headings)"
FIELDS = ("place_column", "state_column", "state_name", "year", "year_column",
          "years_in_headings", "indicator_column", "columns", "fill_merged")
_SHARE = 0.8
_YEAR_HEADER = re.compile(r"year|yr\b|\bfy\b|period|session|financial", re.I)
_CODE_HEADER = re.compile(r"^(s\.?\s*no\.?|sr\.?\s*no\.?|sl\.?\s*no\.?|serial.*|.*\bcode|id|rank|#)$", re.I)
_INDICATOR_HEADER = re.compile(r"indicator|parameter|particular|metric|measure", re.I)
_TITLE_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?:\s*[-–/]\s*((?:19|20)?\d{2}))?(?!\d)")
_TITLE_NOTE = re.compile(r"\(\s*((?:till|upto|up to|until|provisional|partial)[^)]*)\)", re.I)


def _values(series: pd.Series) -> list[str]:
    return [" ".join(str(v).split()) for v in series.tolist() if not fill._empty(v)]


def _share(values: list[str], test) -> float:
    return sum(bool(test(v)) for v in values) / len(values) if values else 0.0


def _is_state(v: str) -> bool:
    return district_crosswalk.lookup_state(v) is not None


def _is_district(v: str) -> bool:
    return bool(district_crosswalk.find_district(v))


def _year_kinds(values: list[str]) -> set:
    return {years.year_kind(years.read_year(v)) for v in values} - {None}


def _filled(series: pd.Series) -> float:
    return len(_values(series)) / len(series) if len(series) else 0.0


def _numeric(df: pd.DataFrame, col) -> bool:
    return scoring.numeric_share(df[[col]]) >= _SHARE and not _CODE_HEADER.match(str(col).strip())


def check_choice(df: pd.DataFrame, field: str, value) -> str | None:
    """The evidence text when `value` fits the table for this choice, else None."""
    cols = [str(c) for c in df.columns]
    if field in ("place_column", "state_column", "year_column", "indicator_column"):
        if field == "year_column" and value == YEAR_HEADINGS:
            n = sum(years.read_year(c) is not None for c in cols)
            return f"{n} column headings are years" if n >= 2 else None
        if value not in cols:
            return None
        vals = _values(df[value])
        if not vals:
            return None
        if field == "place_column":
            share = _share(list(dict.fromkeys(vals)), lambda v: _is_district(v) or _is_state(v))
            return f"{share:.0%} of its values are places in the district list" if share >= 0.6 else None
        if field == "state_column":
            share = _share(list(dict.fromkeys(vals)), _is_state)
            return f"{share:.0%} of its values are states" if share >= 0.6 else None
        if field == "year_column":
            share = _share(vals, lambda v: years.read_year(v) is not None)
            return f"{share:.0%} of its values are years" if share >= _SHARE else None
        text = _share(vals, lambda v: scoring.parse_number(v) is None)
        repeats = len(set(vals)) <= max(1, len(vals) // 2)
        return "its values are names that repeat for each place" if text >= _SHARE and repeats else None
    if field == "state_name":
        hit = district_crosswalk.lookup_state(str(value))
        return f"{hit['state']} is in the state list" if hit else None
    if field == "year":
        year = years.read_year(value)
        return f"{year} is a year" if year else None
    if field == "columns":
        if not isinstance(value, list) or not value or any(str(c) not in cols for c in value):
            return None
        bad = [c for c in value if scoring.numeric_share(df[[str(c)]]) < _SHARE
               and years.read_year(c) is None]
        return None if bad else f"{len(value)} columns are mostly numbers"
    if field == "fill_merged":
        return "filled from merged cells" if isinstance(value, list) and set(value) <= {"state", "year"} else None
    if field == "years_in_headings":
        return "the value headings are years" if value is True else None
    return None


def _title_state(title: str) -> dict | None:
    words = re.findall(r"[A-Za-z&]+", title or "")
    for size in (4, 3, 2, 1):
        for i in range(len(words) - size + 1):
            hit = district_crosswalk.lookup_state(" ".join(words[i:i + size]))
            if hit:
                return hit
    return None


def _title_years(title: str) -> tuple[list[str], str | None]:
    """(the years the title names, the part note after the last one)."""
    found = []
    for m in _TITLE_YEAR.finditer(title or ""):
        year = years.read_year(m.group(0))
        found.append(year or years.read_year(m.group(1)))
    note = _TITLE_NOTE.search(title or "")
    words = note.group(1).split() if note else []
    return [y for y in found if y], " ".join([words[0].lower(), *words[1:]]) if words else None


def _choice(value, how: str, evidence: str) -> dict:
    return {"value": value, "how": how, "evidence": evidence}


def _distinct_years(values: list[str], part_note: str | None) -> list[str]:
    seen = list(dict.fromkeys(y for y in (years.read_year(v) for v in values) if y))
    if part_note and seen:
        latest = max(range(len(seen)), key=lambda i: (int(years.base_year(seen[i])[:4]), i))
        if not years.is_part_year(seen[latest]):
            seen[latest] = years.read_year(seen[latest], part_note=part_note)
    return seen


def propose(df: pd.DataFrame, title: str) -> dict:
    choices: dict = {}
    needs: list[str] = []
    cols = [str(c) for c in df.columns]
    df = df.set_axis(cols, axis=1)
    joined = scoring.joinable(df)
    place = joined["place_column"] if joined else None
    level = joined["level"] if joined else None
    if place:
        choices["place_column"] = _choice(place, "rule", f"{joined['matched']} of {joined['total']} "
                                          "places match the district list")
    else:
        needs.append("place_column")
    taken = {place}

    state_col = joined["state_column"] if joined else None
    if state_col is None:
        state_col = next((c for c in cols if c not in taken
                          and _share(list(dict.fromkeys(_values(df[c]))), _is_state) >= _SHARE), None)
    if state_col and level != "state":
        choices["state_column"] = _choice(state_col, "rule", "its values are states")
    taken.add(state_col)

    title_years, part_note = _title_years(title)
    year_col = next((c for c in cols if c not in taken and _values(df[c])
                     and _share(_values(df[c]), lambda v: years.read_year(v) is not None) >= _SHARE
                     and (_YEAR_HEADER.search(c) or any(not v.isdigit() for v in _values(df[c]) if years.read_year(v)))), None)
    headings = [c for c in cols if c not in taken and years.read_year(c) is not None]
    in_headings = year_col is None and len(headings) >= 2
    year_list: list[str] = []
    if year_col:
        vals = _values(df[year_col])
        year_list = _distinct_years(vals, part_note)
        kinds = _year_kinds(vals)
        text = f"{_share(vals, lambda v: years.read_year(v) is not None):.0%} of its filled values are years"
        if len(kinds) > 1:
            text += "; it holds both kinds: calendar years (2019) and April–March years (2019-2020)"
        choices["year_column"] = _choice(year_col, "rule", text)
        taken.add(year_col)
    elif in_headings:
        year_list = [years.read_year(h) for h in headings]
        choices["year_column"] = _choice(YEAR_HEADINGS, "rule", f"{len(headings)} column headings are years")
        choices["years_in_headings"] = _choice(True, "rule", "the value headings are years")
    elif len(set(title_years)) == 1:
        year = years.read_year(title_years[0], part_note=part_note)
        choices["year"] = _choice(year, "rule", "from the title")
        year_list = [year]
    else:
        needs.append("year")
    if year_col and len(title_years) >= 2 and year_list:
        low, high = title_years[0], title_years[-1]
        start = lambda y: int(years.base_year(y)[:4])  # noqa: E731
        inside = start(low) <= start(year_list[0]) and start(year_list[-1]) <= start(high)
        choices["year_column"]["evidence"] += (
            f"; found {years.base_year(year_list[0])} to {years.base_year(year_list[-1])}, "
            + (f"inside the title's {low} to {high}" if inside else f"outside the title's {low} to {high}"))

    state_name = None
    if "state_column" not in choices and level != "state":
        hit = _title_state(title)
        if hit:
            state_name = _choice(hit["state"], "rule", "from the title")
        else:
            sets = [{e["state"] for e in district_crosswalk.find_district(d)}
                    for d in dict.fromkeys(_values(df[place]))] if place and level == "district" else []
            sets = [s for s in sets if s]
            common = set.intersection(*sets) if sets else set()
            if len(common) == 1 and place:
                state_name = _choice(next(iter(common)), "rule", "every matched district belongs to it")
        if state_name:
            choices["state_name"] = state_name
        elif place:
            needs.append("state")

    # figures
    if in_headings:
        figures = headings
    else:
        taken_all = taken | {place, state_col, year_col}
        figures = [c for c in cols if c not in taken_all and _numeric(df, c)]
    indicator = next((c for c in cols if c not in taken and c not in figures
                      and _INDICATOR_HEADER.search(c) and check_choice(df, "indicator_column", c)), None)
    if indicator and len(figures) >= 1 and not in_headings:
        choices["indicator_column"] = _choice(indicator, "rule", "its values are names that repeat for each place")
    if figures:
        choices["columns"] = _choice(figures, "rule", f"{len(figures)} columns are mostly numbers")
    else:
        needs.append("columns")

    # merged-cell fill: proposed only for a column mostly empty that the fill brings to >= 95%
    # (a title's part note also needs the year fill, to put the note on the last year)
    report, work = {}, df
    if place and level == "district":
        want = []
        # mostly empty, or holding pieces of a name ("Andaman And Nicobar" / "Islands")
        if state_col and (_filled(df[state_col]) < 0.5
                          or not all(_is_state(v) for v in _values(df[state_col]))):
            want.append("state")
        if year_col and (_filled(df[year_col]) < 0.5 or part_note):
            want.append("year")
        if want:
            trial, _ = fill.fill_merged(df, place, state_col, year_col, want, part_note=part_note)
            which = [w for w in want
                     if _filled(trial[state_col if w == "state" else year_col]) >= 0.95]
            if "year" in want and "year" not in which and _filled(df[year_col]) < 0.5 \
                    and "year" not in needs:
                needs.append("year")  # the labels can't be spread safely: the admin chooses
            if which:
                work, report = fill.fill_merged(df, place, state_col, year_col, which,
                                                part_note=part_note)
                n = sum(r["filled"] for r in report.values())
                choices["fill_merged"] = _choice(which, "rule", f"filled from merged cells: {n:,} rows")
                if year_col:
                    year_list = _distinct_years(_values(work[year_col]), part_note)
    matched = total = 0
    after = scoring.joinable(work) if place else None
    if after:
        matched, total = after["matched"], after["total"]
    if year_col and not year_list:
        needs.append("year") if "year" not in needs else None
    return {"choices": choices, "needs": needs, "years": year_list, "fill": report,
            "matched": matched, "total": total, "part_note": part_note}


def item_from(proposal: dict) -> dict:
    """The Save item's fields from the proposal's choices (a year taken from the column
    headings is sent as `years_in_headings`, not as a year column)."""
    item = {k: v["value"] for k, v in (proposal.get("choices") or {}).items() if k in FIELDS}
    if item.get("year_column") == YEAR_HEADINGS:
        item.pop("year_column")
    return item
