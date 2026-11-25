"""The number guard: a model-written text may only use numbers from its facts.

Every number in the text must match a number somewhere in the facts the model
was given (tool results, the run diff), allowing rounding to 0-2 decimals, a
lakh/crore rewording, and a dropped sign on a change ("fell by 10%"). Small
counts (up to 10) are allowed, so "3 KPIs rose" needs no fact. Years and
financial-year labels are not numbers here.
"""
import re

_FY = re.compile(r"\b(?:19|20)\d{2}\s*[-–/]\s*(?:\d{4}|\d{2})\b")
_NUMBER = re.compile(
    r"(?<![\w.])(?<![A-Za-z]-)"            # not part of a word or an id like KPI-26
    r"(?P<sign>[+\-−])?"
    r"(?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?P<pct>\s?%)?"
    r"(?:\s*(?P<scale>lakhs?|crores?|lacs?)\b)?",
    re.IGNORECASE)
SCALES = {"lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "crore": 1e7, "crores": 1e7}


def _matches(text: str) -> list[tuple[str, float]]:
    cleaned = _FY.sub(lambda m: " " * len(m.group(0)), text or "")
    out = []
    for m in _NUMBER.finditer(cleaned):
        raw = m.group("num")
        plain = "," not in raw and "." not in raw
        value = float(raw.replace(",", ""))
        if plain and not m.group("pct") and not m.group("scale") and 1900 <= value <= 2100:
            continue  # a year
        if m.group("scale"):
            value *= SCALES[m.group("scale").lower()]
        if m.group("sign") in ("-", "−"):
            value = -value
        out.append((m.group(0).strip(), value))
    return out


def numbers_in(text: str) -> list[float]:
    return [value for _, value in _matches(text)]


def _fact_numbers(facts) -> list[float]:
    found: list[float] = []

    def walk(item):
        if isinstance(item, bool) or item is None:
            return
        if isinstance(item, (int, float)):
            if item == item:  # not NaN
                found.append(float(item))
        elif isinstance(item, str):
            found.extend(numbers_in(item))
        elif isinstance(item, dict):
            for value in item.values():
                walk(value)
        elif isinstance(item, (list, tuple, set)):
            for value in item:
                walk(value)
    walk(facts)
    return found


def _close(value: float, fact: float) -> bool:
    """`value` is `fact` rounded to 0-2 decimals, as is or reworded in lakh/crore."""
    for scale in (1, 1e5, 1e7):
        for digits in (0, 1, 2):
            shown = round(fact / scale, digits) * scale
            if shown and abs(shown - value) <= 1e-9 * max(1.0, value):
                return True
    return value == 0 and fact == 0


def _supported(value: float, facts: list[float]) -> bool:
    # A written minus must match a negative fact; a positive number may be a
    # change with its sign dropped ("fell by 10%" for -10.04).
    candidates = [f for f in facts if f < 0] if value < 0 else facts
    return any(_close(abs(value), abs(fact)) for fact in candidates)


def unsupported_numbers(text: str, facts: object, *, small_int_max: int = 10) -> list[str]:
    known = _fact_numbers(facts)
    bad = []
    for written, value in _matches(text):
        if value.is_integer() and 0 <= value <= small_int_max:
            continue
        if not _supported(value, known):
            bad.append(written)
    return bad
