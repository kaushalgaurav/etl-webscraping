"""Score one answer against a generated case.

A number counts in any honest wording (18,016,890 · 1,80,16,890 · 1.80 crore · 180.17
lakh), within the case's tolerance (relative for counts, absolute points for %).
Places must all appear, in order when `ordered`. An unanswerable question passes when
the answer gives no figure and says the data doesn't have it.
"""
import re

from app.llm.guard import _matches

REFUSAL = re.compile(r"\b(?:not|no data|n't|unavailable|doesn.t|isn.t|don.t|only (?:has|covers)|"
                     r"no (?:value|figure|record)s?)\b", re.IGNORECASE)


def _plain(text: str) -> str:
    """Any kind of space (gpt-oss writes U+202F, U+00A0) as one plain space, lower case."""
    return re.sub(r"\s+", " ", text or "").lower()


def _numbers(text: str) -> list[float]:
    return [n.value for n in _matches(text)]


def _close(found: float, expected: float, case: dict) -> bool:
    tolerance = float(case.get("tolerance") or 0)
    gap = abs(abs(found) - abs(expected))
    if case.get("tolerance_kind") == "absolute":
        return gap <= tolerance + 1e-9
    return gap <= tolerance * max(abs(expected), 1e-9) + 1e-9


def _fmt(value: float) -> str:
    return f"{value:,.0f}" if abs(value) >= 1000 else f"{value:g}"


def score(case: dict, text: str) -> tuple[bool, list[str]]:
    """(passed, problems) for one answer."""
    problems: list[str] = []
    numbers = _numbers(text or "")
    if case.get("expect_unanswerable"):
        figures = [n for n in _matches(text or "")
                   if n.unit or not (n.value.is_integer() and 0 <= n.value <= 10)]
        if figures:
            problems.append(f"gave a number ({figures[0].written}) for a question the data can't answer")
        if not REFUSAL.search(text or ""):
            problems.append("did not say the data can't answer it")
        return not problems, problems
    for expected in case.get("expect_values") or []:
        if not any(_close(n, expected, case) for n in numbers):
            problems.append(f"expected {_fmt(expected)} (±{case.get('tolerance')}"
                            f"{'' if case.get('tolerance_kind') == 'absolute' else ' relative'}); "
                            f"the answer's numbers: {', '.join(_fmt(n) for n in numbers[:6]) or 'none'}")
    places = case.get("expect_places") or []
    lowered = _plain(text)
    positions = [lowered.find(_plain(p)) for p in places]
    missing = [p for p, at in zip(places, positions) if at < 0]
    if missing:
        problems.append(f"missing place(s): {', '.join(missing)}")
    elif case.get("ordered") and positions != sorted(positions):
        problems.append(f"places in the wrong order (expected {', '.join(places)})")
    absent = [w for w in case.get("keywords") or [] if _plain(w) not in lowered]
    if absent:
        problems.append(f"missing word(s): {', '.join(absent)}")
    return not problems, problems
