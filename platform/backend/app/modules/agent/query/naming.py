"""Readable, unique column names for Nima's view, made from figure labels.

"Number of Home deliveries" -> `home_deliveries`; "% Home deliveries to Total
Reported Deliveries" -> `pct_home_deliveries_to_total_reported_deliveries`. Names
are lower-case snake_case, at most 60 characters, never an SQL keyword, never
starting with a digit, and unique (a repeat gets `_2`, `_3`…). The same labels
always give the same names: callers pass them in a fixed order.
"""
import re
from functools import lru_cache

import duckdb

MAX_LENGTH = 60
_DROP_PREFIX = re.compile(r"^(?:total number of|number of|no\.? of)\s+", re.IGNORECASE)
_SAFE = re.compile(r"^[a-z][a-z0-9_]*$")


@lru_cache(maxsize=1)
def keywords() -> frozenset[str]:
    con = duckdb.connect(":memory:")
    try:
        rows = con.execute("SELECT keyword_name FROM duckdb_keywords() "
                           "WHERE keyword_category <> 'unreserved'").fetchall()
    finally:
        con.close()
    return frozenset(r[0].lower() for r in rows)


def is_safe(name: str) -> bool:
    return bool(_SAFE.match(name)) and len(name) <= MAX_LENGTH and name not in keywords()


def slug(label: str) -> str:
    text = _DROP_PREFIX.sub("", str(label or "").strip())
    # "Sex Ratio at birth ( Female Live Births/ Male Live Births *1000)" -> sex_ratio_at_birth:
    # the bracketed part explains the figure (the catalogue keeps the full label).
    text = re.sub(r"\([^)]*\)", " ", text).strip() or text
    text = text.replace("%", " pct ").replace("&", " and ").replace("+", " plus ")
    text = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "value"
    if len(text) > MAX_LENGTH:
        text = text[:MAX_LENGTH].rsplit("_", 1)[0] or text[:MAX_LENGTH]
    if text[0].isdigit():
        text = f"n_{text}"[:MAX_LENGTH]
    if text in keywords():
        text = f"{text}_value"
    return text


def column_names(labels: dict[str, str], reserved: set[str] = frozenset()) -> dict[str, str]:
    """{original id: label} -> {original id: unique readable name}, in the dict's order."""
    taken = set(reserved)
    out = {}
    for key, label in labels.items():
        base = slug(label)
        name, n = base, 2
        while name in taken:
            suffix = f"_{n}"
            name = base[:MAX_LENGTH - len(suffix)] + suffix
            n += 1
        taken.add(name)
        out[key] = name
    return out
