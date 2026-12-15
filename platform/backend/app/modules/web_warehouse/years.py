"""Years kept as written: `2019` (calendar), `2019-2020` (April–March, HMIS's form) and part years
(`2024 (till April)`). Financial years join HMIS's report_year."""
import re
from datetime import date

FIRST_YEAR = 2005
FIRST_KNOWN_YEAR = 1990

_YEAR = re.compile(r"^(?:FY\s*)?(\d{4})\s*[-–—/]\s*(\d{2}|\d{4})$", re.IGNORECASE)


def financial_years(today: date | None = None) -> list[str]:
    """2005-2006 up to the financial year containing `today` (years start 1 April)."""
    today = today or date.today()
    last = today.year if today.month >= 4 else today.year - 1
    return [f"{y}-{y + 1}" for y in range(FIRST_YEAR, last + 1)]


def normalise_year(text: str | None) -> str | None:
    """'2019-20', '2019–20', 'FY 2019-20', '2019/2020' -> '2019-2020'; anything else None.

    A bare '2019' could be a calendar or a financial year, so it is never
    guessed.
    """
    if text is None:
        return None
    match = _YEAR.match(str(text).strip())
    if not match:
        return None
    first, second = int(match.group(1)), match.group(2)
    following = first + 1
    if len(second) == 2:
        if int(second) != following % 100:
            return None
    elif int(second) != following:
        return None
    return f"{first}-{following}"


_READ = re.compile(
    r"^(?:FY\s*)?(\d{4})(?:\s*[-–—/]\s*(\d{2}|\d{4}))?"
    r"(?:\s*\(?\s*(till|upto|up\s+to|until|provisional|partial)(?:\s+([A-Za-z]+))?\s*\)?)?$",
    re.IGNORECASE)
_PART = re.compile(r"^(\d{4}(?:-\d{4})?) \((.+)\)$")


def read_year(text, part_note: str | None = None) -> str | None:
    """Any year text -> '2019', '2019-2020' or '2024 (till April)'; None if it isn't a year."""
    if text is None:
        return None
    match = _READ.match(" ".join(str(text).split()))
    if not match:
        return None
    first, second, word, month = match.groups()
    first_year = int(first)
    if first_year < FIRST_KNOWN_YEAR or first_year > date.today().year + 1:
        return None
    year = first
    if second is not None:
        following = first_year + 1
        if (len(second) == 2 and int(second) != following % 100) or \
                (len(second) == 4 and int(second) != following):
            return None
        year = f"{first_year}-{following}"
    note = None
    if word:
        note = " ".join(word.lower().split()) + (f" {month}" if month else "")
        if not month and part_note and part_note.split()[0].lower() == word.lower().split()[0]:
            note = None   # the title says which month: "2024 Till" + "(till April)"
    note = note or (" ".join(part_note.split()) if part_note else None)
    return f"{year} ({note})" if note else year


def is_part_year(year: str | None) -> bool:
    return bool(year) and _PART.match(str(year)) is not None


def base_year(year: str | None) -> str | None:
    if not year:
        return None
    part = _PART.match(str(year))
    return part.group(1) if part else str(year)


def year_kind(year: str | None) -> str | None:
    """'calendar' (2019), 'financial' (2019-2020); a part year has its base year's kind."""
    base = base_year(year)
    if not base:
        return None
    if re.fullmatch(r"\d{4}", base):
        return "calendar"
    return "financial" if re.fullmatch(r"\d{4}-\d{4}", base) else None


def known_years(today: date | None = None) -> list[str]:
    """1990 up to now, calendar and financial, by start year with the calendar year first."""
    today = today or date.today()
    last_financial = today.year if today.month >= 4 else today.year - 1
    out = []
    for y in range(FIRST_KNOWN_YEAR, today.year + 1):
        out.append(str(y))
        if y <= last_financial:
            out.append(f"{y}-{y + 1}")
    return out
