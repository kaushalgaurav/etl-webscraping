"""A source card "% A Vs B" that a feed sends as its two counts (A, and B the base) becomes a
real % figure: A ÷ B × 100 per state, India as total ÷ total (2026-12-09, survey 5487:
"% Verified Healthcare Professionals Vs Council Data" held only the council count, 170,902
for Kerala, and was read as Kerala's rate; the ABHA card's "Value2" is the estimated
population). Pairs come only from the source's own grouping (one feed table titled "% A Vs B"
holding exactly two figures), never from names alone.

- The base is the field named like a total ("HPR Total …", "value2"); otherwise the one whose
  name shares a word with A while the other doesn't. Neither: no pairing.
- A state whose base is 0 or missing gets no % (never 0%, never infinite), and is named.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import pandas as pd

TITLE = re.compile(r"^\s*%\s*(?P<a>.+?)\s+vs\.?\s+(?P<b>.+?)\s*$", re.IGNORECASE)
BASE_FIELD = re.compile(r"\btotal\b|^\s*value\s*\d+\s*$", re.IGNORECASE)
_STOP = {"of", "the", "on", "in", "to", "and", "data", "vs", "total", "value", "created"}
RATIO_RANGE = (0.1, 300.0)  # India's total ÷ total, as a %: outside it the pair is not a share


def _words(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z]+", text.lower()):
        w = w[:-1] if len(w) > 3 and w.endswith("s") else w
        if w not in _STOP:
            out.add(w)
    return out


@dataclass
class Share:
    title: str          # the card: "% Verified Healthcare Professionals Vs Council Data (2021)"
    part: str           # column id of A
    base: str           # column id of B
    base_name: str      # B in words: "Council Data (2021)"
    rows: pd.DataFrame = field(default_factory=pd.DataFrame)   # state, year, value (%)
    numerator: float = 0.0
    denominator: float = 0.0
    with_base: int = 0
    without_base: list[str] = field(default_factory=list)

    @property
    def india(self) -> float:
        return self.numerator / self.denominator * 100


def _pair(fields: dict[str, str], a: str) -> tuple[str, str] | None:
    """(part column, base column) of a card's two fields, or None when it can't be told."""
    if len(fields) != 2:
        return None
    totals = [c for c, name in fields.items() if BASE_FIELD.search(name)]
    if len(totals) == 1:
        base = totals[0]
    else:
        named = [c for c, name in fields.items() if _words(name) & _words(a)]
        if len(named) != 1:
            return None
        base = next(c for c in fields if c != named[0])
    return next(c for c in fields if c != base), base


def find(groups: dict[str, tuple[str, str]] | None, sdf: pd.DataFrame | None, state: str) -> list[Share]:
    """`groups`: column id -> (its feed table's title, its field name)."""
    if not groups or sdf is None or sdf.empty:
        return []
    by_title: dict[str, dict[str, str]] = {}
    for column, (title, name) in groups.items():
        if column in sdf.columns and TITLE.match(title or ""):
            by_title.setdefault(title, {})[column] = name
    out = []
    for title, fields in by_title.items():
        a, b = TITLE.match(title).group("a"), TITLE.match(title).group("b")
        pair = _pair(fields, a)
        if pair is None:
            continue
        part, base = pair
        frame = sdf[[state, "year", part, base]].copy()
        frame[part], frame[base] = pd.to_numeric(frame[part], errors="coerce"), pd.to_numeric(frame[base], errors="coerce")
        frame = frame[frame[part].notna()]
        ok = frame[base].notna() & (frame[base] > 0)
        share = Share(title=title.strip(), part=part, base=base, base_name=b.strip())
        latest = frame[frame["year"] == frame["year"].max()]
        latest_ok = latest[latest[base].notna() & (latest[base] > 0)]
        share.numerator, share.denominator = float(latest_ok[part].sum()), float(latest_ok[base].sum())
        if not share.denominator or not RATIO_RANGE[0] <= share.india <= RATIO_RANGE[1]:
            continue
        share.with_base = int(latest_ok[state].nunique())
        missing = latest.loc[~latest.index.isin(latest_ok.index)]
        share.without_base = [f"{st} ({n:,.0f} {fields[part]})" for st, n in
                              sorted(zip(missing[state].astype(str), missing[part]))]
        rows = frame[ok].assign(value=frame[ok][part] / frame[ok][base] * 100)
        share.rows = rows.rename(columns={state: "state"})[["state", "year", "value"]].reset_index(drop=True)
        out.append(share)
    return out


def definition(share: Share, part_label: str) -> str:
    return (f"{part_label} as a % of {share.base_name}, for each state (the source's own two counts). "
            f"India: {share.india:.1f}% ({share.numerator:,.0f} of {share.denominator:,.0f}, "
            f"{share.with_base} states with a base).")


def caution(share: Share) -> str | None:
    if not share.without_base:
        return None
    return (f"The source records no {share.base_name} for {', '.join(share.without_base)}: there is no % "
            f"for them (never 0%); give their count instead. India: {share.india:.1f}% across the "
            f"{share.with_base} states with a base, for comparison.")


def base_label(share: Share) -> str:
    return f"{share.base_name}: the base of “{share.title}”"


def base_caution(share: Share) -> str:
    return (f"This is the base of “{share.title}” (a count, not a %). The % itself is its own figure "
            f"“{share.title}”.")
