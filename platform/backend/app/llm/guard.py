"""The number guard: a model-written text may only use numbers from its facts.

Every number in the text must match a number somewhere in the facts the model
was given (tool results, the run diff), allowing rounding to 0-2 decimals, a
lakh/crore (or million/billion) rewording, and a dropped sign on a change ("fell by 10%"). Small
counts (up to 10) are allowed, so "3 KPIs rose" needs no fact. Years and
financial-year labels are not numbers here. Digits grouped with thin or no-break spaces
("25 855 981", as gpt-oss writes) are one number, and a large whole number rounded to
thousands or more keeps at least 4 real digits ("1,592,462,000" for 1,592,461,986).
"""
import re
from dataclasses import dataclass

# Any hyphen or dash between the years: models often write '2026‑2027' (U+2011).
_FY = re.compile(r"\b(?:19|20)\d{2}\s*[-\u2010-\u2015\u2212/]\s*(?:\d{4}|\d{2})\b")
_NUMBER = re.compile(
    r"(?<![\w.])(?<![A-Za-z][-\u2010-\u2015])"  # not part of a word or a name like KPI-26 / COVID‑19
    r"(?P<sign>[+\-−])?"
    r"(?P<num>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d{1,3}(?:[\u00a0\u2009\u202f]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?P<pct>\s?%)?"
    r"(?:\s*(?P<scale>lakhs?|crores?|lacs?|millions?|billions?)\b)?",
    re.IGNORECASE)
SCALES = {"lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "crore": 1e7, "crores": 1e7,
          "million": 1e6, "millions": 1e6, "billion": 1e9, "billions": 1e9}


_YEAR_CONTEXT = re.compile(
    r"(?:\b(?:in|since|year|years|fy|from|to|until|till|by|during|between|and|of|before|after|"
    r"jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february|march|april|june|"
    r"july|august|september|october|november|december)\W{0,3})$", re.IGNORECASE)


_MONTH_AFTER = re.compile(
    r"^\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b", re.IGNORECASE)


@dataclass
class _Number:
    written: str
    value: float
    scale: float = 1.0       # 1e5 / 1e7 when written with lakh / crore
    unit: bool = False       # written with % or a scale word


def _matches(text: str) -> list[_Number]:
    cleaned = _FY.sub(lambda m: " " * len(m.group(0)), text or "")
    out = []
    for m in _NUMBER.finditer(cleaned):
        raw = m.group("num")
        plain = raw.isdigit()
        value = float(re.sub(r"[,\u00a0\u2009\u202f]", "", raw))
        scale_word = m.group("scale")
        if plain and not m.group("pct") and not scale_word and 1900 <= value <= 2100 \
                and _YEAR_CONTEXT.search(cleaned[max(0, m.start() - 16):m.start()]):
            continue  # used as a year ("in 2023", "16 Nov 2026")
        if plain and not m.group("pct") and not scale_word and 1 <= value <= 31 \
                and _MONTH_AFTER.search(cleaned[m.end():m.end() + 12]):
            continue  # a day of the month ("16 Nov")
        scale = SCALES[scale_word.lower()] if scale_word else 1.0
        value *= scale
        if m.group("sign") in ("-", "−"):
            value = -value
        out.append(_Number(m.group(0).strip(), value, scale,
                           bool(m.group("pct") or scale_word)))
    return out


def numbers_in(text: str) -> list[float]:
    return [n.value for n in _matches(text)]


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


def _close(number: _Number, fact: float) -> bool:
    """`number` is `fact` rounded to 0-3 decimals; or, when written in lakh/crore,
    `fact` in that unit rounded to 1-2 decimals ("4.2 lakh" for 4,19,876)."""
    value, fact = abs(number.value) / number.scale, abs(fact) / number.scale
    eps = 1e-9 * max(1.0, value)
    # `value` is written with d decimals and lies within half a unit of the d-th decimal of
    # `fact`: a half rounds up even when the float holds 99.62499... for 99.625.
    if any(abs(round(value, d) - value) <= eps and abs(fact - value) <= 0.5 * 10 ** -d + eps
           for d in ((0, 1, 2, 3) if number.scale == 1.0 else (1, 2))):
        return True
    return _rounded_whole(number, fact)


ROUNDED_DIGITS = 4  # "1,592,462,000" for 1,592,461,986: kept digits before the trailing zeros


def _rounded_whole(number: _Number, fact: float) -> bool:
    """A large whole number written rounded to thousands or more, still with at least
    ROUNDED_DIGITS real digits ("103,060,000" for 103,061,830; never "100,000" for 97,000)."""
    digits = re.sub(r"\D", "", number.written.split(".")[0])
    zeros = len(digits) - len(digits.rstrip("0"))
    if number.scale != 1.0 or "." in number.written or zeros < 3 or len(digits) - zeros < ROUNDED_DIGITS:
        return False
    return abs(abs(fact) - abs(number.value)) <= 0.5 * 10 ** zeros


def _supported(number: _Number, facts: list[float]) -> bool:
    # A written minus must match a negative fact; a positive number may be a
    # change with its sign dropped ("fell by 10%" for -10.04).
    candidates = [f for f in facts if f < 0] if number.value < 0 else facts
    return any(_close(number, fact) for fact in candidates)


def unsupported_numbers(text: str, facts: object, *, small_int_max: int = 10) -> list[str]:
    known = _fact_numbers(facts)
    bad = []
    for number in _matches(text):
        if not number.unit and number.value.is_integer() and 0 <= number.value <= small_int_max:
            continue  # a small count ("3 KPIs rose"); with % or lakh it is still checked
        if not _supported(number, known):
            bad.append(number.written)
    return bad
