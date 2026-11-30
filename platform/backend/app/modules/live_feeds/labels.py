"""Names for a live feed's figures, read from the page the feed belongs to.

A feed calls its figures `value`, `value2`, `hfrTotal`; the page shows them as
"Ayushman Bharat Health Accounts (ABHA)" or "% ABHAs Created Vs Est. Population".
Two things are read from the rendered page:

- `page_numbers`: every number written on the page, with the label it sits
  under ("Overall" under "Ayushman Bharat Health Accounts (ABHA)"). A count
  figure whose total over the places is within 2% of such a number takes that
  label: a check against the page itself, not a guess.
- `page_headings`: the chart and card titles, with the column labels next to
  them. The assistant may only choose among these (`naming.guess`).
"""
import re
from dataclasses import dataclass

from bs4 import BeautifulSoup

TOLERANCE = 0.02
MAX_HEADINGS = 80
MAX_TITLE = 120
# Lone letters like "B" or "L" are left out: "3 B" is more often 3 beds than 3 billion.
_UNITS = {"cr": 1e7, "crore": 1e7, "crores": 1e7, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5,
          "k": 1e3, "mn": 1e6, "million": 1e6, "bn": 1e9, "billion": 1e9}
_NUMBER = re.compile(r"^(\d{1,3}(?:,\d{2,3})+|\d+)(\.\d+)?\s*([A-Za-z]+)?$")
# A label that says which part of a figure this is, not what the figure is.
_QUALIFIER = re.compile(r"^(today|yesterday|overall|total|grand total|cumulative|till date|"
                        r"all|current month.*|this month.*|current year.*|this year.*|"
                        r"month.*|year.*|last \d+ days?)$", re.I)
_PERIODLESS = re.compile(r"^(overall|total|grand total|cumulative|till date|all)$", re.I)
_LETTERS = re.compile(r"[A-Za-z]{2,}")
_HEADING_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6"]


@dataclass
class PageNumber:
    value: float
    text: str
    title: str
    qualifier: str


def parse_number(text: str) -> float | None:
    """`98,97,53,978` → 989753978; `5.8 Lakh` → 580000; anything else → None."""
    match = _NUMBER.match(text.strip())
    if not match:
        return None
    whole, frac, unit = match.groups()
    if unit and unit.lower() not in _UNITS:
        return None
    value = float(whole.replace(",", "") + (frac or ""))
    return value * _UNITS[unit.lower()] if unit else value


def _soup(html: str) -> BeautifulSoup:
    soup = BeautifulSoup(html or "", "lxml")
    for el in soup(["script", "style", "noscript", "template"]):
        el.decompose()
    for el in soup.select("[class*=modal]"):  # login and feedback dialogs
        el.decompose()
    return soup


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _is_label(text: str) -> bool:
    return bool(_LETTERS.search(text)) and parse_number(text) is None


def _is_part(label: str) -> bool:
    """A lone short word next to a number (Public, Private, Female) names a part
    of the card's figure, not the figure."""
    return " " not in label and len(label) <= 12


def _inside(node, container) -> bool:
    return node is container or any(p is container for p in node.parents)


def page_numbers(html: str) -> list[PageNumber]:
    out = []
    for node in _soup(html).find_all(string=True):
        text = _clean(node)
        value = parse_number(text) if text else None
        if value is None or value < 1:
            continue
        inner, container, qualifier, title = node, node.parent, "", ""
        for _ in range(6):
            if container is None:
                break
            labels = [_clean(s) for s in container.find_all(string=True)
                      if _clean(s) and not _inside(s, inner) and _is_label(_clean(s))]
            for label in labels:
                # Period and filter labels (Overall, Last 30 Days, Public) say which
                # part of a figure this is; the nearest one is kept, the rest skipped.
                if _QUALIFIER.match(label) or _is_part(label):
                    qualifier = qualifier or label
                    continue
                title = label[:MAX_TITLE]
                break
            if title:
                break
            inner, container = container, container.parent
        if title:
            out.append(PageNumber(value=value, text=text, title=title, qualifier=qualifier))
    return out


def page_headings(html: str) -> list[dict]:
    """[{title, columns}] for each chart / card title, in page order."""
    soup = _soup(html)
    found = soup.find_all(lambda el: el.name in _HEADING_TAGS or any(
        "title" in c or "heading" in c for c in (el.get("class") or [])))
    found = [el for el in found if not any(_inside(other, el) for other in found if other is not el)]
    out, seen = [], set()
    for el in found:
        title = _clean(el.get_text(" "))[:MAX_TITLE]
        if not _LETTERS.search(title) or title in seen:
            continue
        seen.add(title)
        out.append({"title": title, "columns": _columns(el, found)})
        if len(out) >= MAX_HEADINGS:
            break
    return out


def _columns(heading, headings: list) -> list[str]:
    """Column labels of the card this heading belongs to: its table headers, or
    else the short labels beside the title (sort buttons, legends)."""
    for parent in list(heading.parents)[:3]:
        if sum(1 for h in headings if _inside(h, parent)) > 1:
            return []  # reached a block holding several cards
        cells = [_clean(th.get_text(" ")) for th in parent.find_all("th")]
        if not cells:
            cells = [_clean(t) for t in parent.find_all(string=True)
                     if not _inside(t, heading) and _is_label(_clean(t))]
            if len(cells) > 12:
                cells = []  # prose, not labels
        cells = list(dict.fromkeys(c for c in cells if c and len(c) <= 40))
        if cells:
            return cells[:8]
    return []


def match_totals(indicators: dict[str, str], rows: list[dict],
                 numbers: list[PageNumber]) -> dict[str, dict]:
    """{field: {name, how: "page", evidence}} for count figures whose total over
    the places is within 2% of a number written on the page."""
    out = {}
    for field, kind in indicators.items():
        if kind != "count":
            continue
        values = [r["values"].get(field) for r in rows]
        total = sum(v for v in values if isinstance(v, (int, float)))
        if total <= 0:
            continue
        close = [n for n in numbers if abs(n.value - total) / n.value <= TOLERANCE]
        if not close:
            continue
        best = min(close, key=lambda n: abs(n.value - total))
        name = best.title
        if best.qualifier and not _PERIODLESS.match(best.qualifier):
            name = f"{name} — {best.qualifier}"
        out[field] = {"name": name, "how": "page",
                      "evidence": f"{best.qualifier} {best.text}".strip()}
    return out
