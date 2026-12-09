"""The place check: a number written right next to a place must be that place's number.

The number guard (`guard.py`) only asks whether a number exists somewhere in the
facts, so "Bihar 45%" passes when 45% is Uttar Pradesh's figure. This check
pairs each number in the answer with the place written right beside it and asks
whether the facts hold that number for that place.

Facts: in a row that names a place (`name`, `state`, `district`, `group_label`,
… beside a `value`; or a `place` key), every number belongs to that place; the
place applies to everything inside the row too. A number found outside any
such row belongs to no place, and may then be written beside any place.

Deliberately cautious, so a correct answer is not thrown away:
- a number is paired only with the nearest place before it, with no other
  number in between (or, failing that, a place right after it: "45% in Bihar");
- it is flagged only when every copy of it in the facts belongs to other places.
"""
import json
import re
from dataclasses import dataclass

from app.llm.guard import _close, _matches

_ROW_PLACE_KEYS = ("name", "state", "state_name", "district", "district_name", "group_label")
_PLACE_KEY = "place"
_BEFORE_CHARS = 60
_AFTER_CHARS = 25
_SEGMENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(])|\n")


@dataclass
class _Fact:
    value: float
    places: frozenset[str]   # empty = belongs to no place


def _row_places(node: dict) -> set[str]:
    """The place a dict is about: a row with a value and a place name, or a `place` key."""
    found = set()
    place = node.get(_PLACE_KEY)
    if isinstance(place, str) and place.strip():
        found.add(place.strip())
    if "value" in node:
        for key in _ROW_PLACE_KEYS:
            value = node.get(key)
            if isinstance(value, str) and value.strip():
                found.add(value.strip())
    return found


def _as_structure(item):
    """Tool results come back from storage as JSON text."""
    if isinstance(item, str) and item[:1] in "{[":
        try:
            return json.loads(item)
        except ValueError:
            return item
    return item


def _collect(facts) -> tuple[list[_Fact], set[str]]:
    out: list[_Fact] = []
    places: set[str] = set()

    def walk(item, owner: frozenset[str]):
        item = _as_structure(item)
        if isinstance(item, bool) or item is None:
            return
        if isinstance(item, (int, float)):
            if item == item:
                out.append(_Fact(float(item), owner))
        elif isinstance(item, str):
            out.extend(_Fact(n.value, owner) for n in _matches(item))
        elif isinstance(item, dict):
            own = _row_places(item)
            places.update(own)
            inner = frozenset(own) if own else owner
            for value in item.values():
                walk(value, inner)
        elif isinstance(item, (list, tuple, set)):
            for value in item:
                walk(value, owner)

    walk(facts, frozenset())
    return out, places


def _place_pattern(places: set[str]) -> re.Pattern | None:
    names = sorted((p for p in places if len(p) >= 3), key=len, reverse=True)
    if not names:
        return None
    return re.compile(r"(?<![\w])(" + "|".join(re.escape(n) for n in names) + r")(?![\w])",
                      re.IGNORECASE)


def _canonical(name: str, places: set[str]) -> str:
    return next((p for p in places if p.lower() == name.lower()), name)


def _attributed(segment: str, start: int, end: int, pattern: re.Pattern,
                number_spans: list[tuple[int, int]]) -> list[str]:
    """The place written beside the number at [start, end): the nearest before it with no
    other number in between; only when there is none, a place right after it with none
    in between ("45% in Bihar")."""
    before = [m for m in pattern.finditer(segment) if m.end() <= start
              and start - m.end() <= _BEFORE_CHARS]
    if before:
        m = max(before, key=lambda x: (x.end(), len(x.group(0))))
        if not any(m.end() <= s and e <= start for s, e in number_spans if (s, e) != (start, end)):
            return [m.group(0)]
    after = [m for m in pattern.finditer(segment) if m.start() >= end
             and m.start() - end <= _AFTER_CHARS]
    if after:
        m = min(after, key=lambda x: x.start())
        if not any(end <= s and e <= m.start() for s, e in number_spans if (s, e) != (start, end)):
            return [m.group(0)]
    return []


def misplaced_numbers(text: str, facts, *, small_int_max: int = 10) -> list[str]:
    """Numbers written beside a place whose facts hold that number only for other places.
    Each entry reads like "45% (the figure for Uttar Pradesh, not Bihar)"."""
    known, places = _collect(facts)
    pattern = _place_pattern(places)
    if pattern is None:
        return []
    bad = []
    for segment in _SEGMENT.split(text or ""):
        numbers = list(_numbers_with_spans(segment))
        spans = [(s, e) for _, s, e in numbers]
        for number, start, end in numbers:
            if not number.unit and number.value.is_integer() and 0 <= number.value <= small_int_max:
                continue
            beside = _attributed(segment, start, end, pattern, spans)
            if not beside:
                continue
            copies = [f for f in known if _close(number, f.value)]
            if not copies or any(not f.places for f in copies):
                continue  # not in the facts (the number guard's job) or tied to no place
            owners = {p.lower() for f in copies for p in f.places}
            if any(name.lower() in owners for name in beside):
                continue
            real = sorted({p for f in copies for p in f.places})[:3]
            bad.append(f"{number.written} (the figure for {' / '.join(real)}, not "
                       f"{_canonical(beside[0], places)})")
    return bad


def _numbers_with_spans(segment: str):
    """The guard's numbers of a segment, with where each was written."""
    position = 0
    for number in _matches(segment):
        at = segment.find(number.written, position)
        if at < 0:
            continue
        position = at + len(number.written)
        yield number, at, position
