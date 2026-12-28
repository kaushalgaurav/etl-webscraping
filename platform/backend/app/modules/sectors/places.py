"""Place names (spec §5.4): India, states and districts through the ETL's crosswalk; anything
else keeps its name with level `other`. India from its states: `national.py`."""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from app.constants.district_crosswalk import find_district, lookup_district, lookup_state

NATIONAL = {"india", "all india", "total india", "india total", "all-india", "national"}
PLACE_WORDS = {"location", "state", "states", "district", "districts", "country", "place", "region", "area",
               "ut", "province", "city", "block", "geography", "geo", "territory"}


def _flat(name) -> str:
    return re.sub(r"\s+", " ", str(name or "")).strip().lower()


@dataclass(frozen=True)
class Place:
    name: str                      # as written in the file
    level: str                     # india | state | district | other
    state: str | None = None
    state_id: int | None = None
    unique_id: int | None = None   # district master id (Census 2011 shapes are keyed state-district)
    district_id: int | None = None
    district: str | None = None


@lru_cache(maxsize=20000)
def match(name: str, state: str | None = None) -> Place:
    """The place a name stands for. A district is looked up in its state when the table has a
    state column, else only when its name is unique in India."""
    flat = _flat(name)
    if flat in NATIONAL:
        return Place(name, "india")
    if state is None:
        hit = lookup_state(name)
        if hit:
            return Place(name, "state", hit["state"], int(hit["state_id"]))
        found = find_district(name)
        hit = found[0] if len(found) == 1 else None
    else:
        hit = lookup_district(state, name)
    if hit:
        return Place(name, "district", hit.get("state"), _int(hit.get("state_id")), _int(hit.get("unique_id")),
                     _int(hit.get("district_id")), hit.get("district"))
    return Place(name, "other")


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def known(name) -> bool:
    return match(str(name)).level != "other"
