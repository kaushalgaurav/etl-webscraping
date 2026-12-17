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


NOTE_WORDS = r"till|upto|up\s+to|until|provisional|partial"
MAX_NOTE = 28   # "2019-2020 (" + note + ")" fits the VARCHAR(40) year columns
_READ = re.compile(
    r"^(?:FY\s*)?(\d{4})(?:\s*[-–—/]\s*(\d{2}|\d{4}))?"
    rf"(?:\s*\(?\s*((?:{NOTE_WORDS})(?:\s+[A-Za-z0-9][A-Za-z0-9 .,/'’-]*?)?)\s*\)?)?$",
    re.IGNORECASE)
_KEYWORD_ONLY = re.compile(rf"^(?:{NOTE_WORDS})$", re.IGNORECASE)
_EXCEL_FLOAT = re.compile(r"^(\d{4})\.0+$")
_PART = re.compile(r"^(\d{4}(?:-\d{4})?) \((.+)\)$")


def clean_note(text) -> str | None:
    """A part note as every year is written with it: one space between words, the keyword in
    lower case ("Till 30th April" -> "till 30th April"), cut at a word to MAX_NOTE characters.
    `read_year` reads back whatever this returns."""
    words = " ".join(str(text or "").split()).strip(" ()").split(" ")
    if not words or not words[0]:
        return None
    note = " ".join([words[0].lower(), *words[1:]])
    if len(note) > MAX_NOTE:
        note = note[:MAX_NOTE + 1].rsplit(" ", 1)[0].rstrip(" .,/-")
    return note or None


def _last_years(today: date) -> tuple[int, int]:
    """(the latest calendar year, the start of the latest financial year) that can hold data."""
    return today.year, (today.year if today.month >= 4 else today.year - 1)


def read_year(text, part_note: str | None = None, today: date | None = None) -> str | None:
    """Any year text -> '2019', '2019-2020' or '2024 (till April)'; None if it isn't a year,
    or is a year that hasn't started yet (the same limit as `known_years`)."""
    if text is None:
        return None
    flat = " ".join(str(text).split())
    excel = _EXCEL_FLOAT.match(flat)       # a spreadsheet's number cell: 2019.0
    match = _READ.match(excel.group(1) if excel else flat)
    if not match:
        return None
    first, second, written = match.groups()
    first_year = int(first)
    last_calendar, last_financial = _last_years(today or date.today())
    if first_year < FIRST_KNOWN_YEAR or first_year > (last_financial if second else last_calendar):
        return None
    year = first
    if second is not None:
        following = first_year + 1
        if (len(second) == 2 and int(second) != following % 100) or \
                (len(second) == 4 and int(second) != following):
            return None
        year = f"{first_year}-{following}"
    title_note = clean_note(part_note) if part_note else None
    note = clean_note(written) if written else None
    if note and title_note and _KEYWORD_ONLY.match(note) \
            and title_note.split()[0] == note.split()[0]:
        note = None   # the title says which month: "2024 Till" + "(till April)"
    note = note or title_note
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
    last_calendar, last_financial = _last_years(today or date.today())
    out = []
    for y in range(FIRST_KNOWN_YEAR, last_calendar + 1):
        out.append(str(y))
        if y <= last_financial:
            out.append(f"{y}-{y + 1}")
    return out
