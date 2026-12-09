"""District master: state/district name -> stable state, district and unique ids.

Every source names a district differently — HMIS writes "Kaimur (Bhabua)",
the census "Kaimur (Bhabua)", PLFS "Kaimur". Joining on the name alone is
therefore unreliable, and joining on a source's own district code is worse:
the codes differ between sources entirely. `district_crosswalk.tsv` is the
one list all of them resolve to, giving `unique_id` as the join key.

Matching is on a normalised name and is scoped to the state, because district
names repeat across states — "Aurangabad" is in both Bihar and Maharashtra,
"Bilaspur" in both Himachal Pradesh and Chhattisgarh, "Balrampur" in both
Uttar Pradesh and Chhattisgarh. A name-only lookup would silently pick one.
"""
import csv
import re
from functools import lru_cache
from pathlib import Path

from app.constants.state_aliases import STATE_ALIASES

TSV_PATH = Path(__file__).with_name("district_crosswalk.tsv")

# Punctuation and the words sources add or drop around a district name.
_NOISE = re.compile(
    r"\b(district|distt|dist|zila|zilla|division|city|rural|urban)\b", re.I
)


def normalise(name: str) -> str:
    """Lowercase, drop punctuation and filler words, collapse whitespace."""
    text = str(name).strip().lstrip("_")
    text = text.replace("&", " and ")
    text = _NOISE.sub(" ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def canonical_state(name: str) -> str:
    """Canonical state spelling, via the shared alias table."""
    key = str(name).strip().lstrip("_").lower()
    return STATE_ALIASES.get(key, str(name).strip().lstrip("_"))


@lru_cache(maxsize=1)
def _all_entries() -> list[tuple[str, dict]]:
    """Every master row as (state key, entry), in file order."""
    out = []
    with TSV_PATH.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            state, district = row.get("state", ""), row.get("district", "")
            if not state or not district:
                continue
            out.append((normalise(canonical_state(state)), {
                "state": state,
                "district": district,
                "state_id": int(row["state_id"]),
                "district_id": int(row["district_id"]),
                "unique_id": int(row["unique_id"]),
            }))
    return out


class DuplicateDistrictId(ValueError):
    """Two districts share a unique_id: the merge would join them as one place."""


def check_unique_ids() -> None:
    """Refuse a district list where two districts share an id. The id used to be the
    state code and district code glued together as text, so J&K (1) + Ganderbal (11)
    and Sikkim (11) + North District (1) were both 111 and the merge joined them
    (fixed 2026-12-08: the 2-digit-state side got state_id * 1000 + district_id).
    Called at startup, so a bad edit stops the server instead of mixing data."""
    seen: dict[int, str] = {}
    clashes = []
    for _, entry in _all_entries():
        name = f"{entry['district']} ({entry['state']})"
        if entry["unique_id"] in seen:
            clashes.append(f"{entry['unique_id']}: {seen[entry['unique_id']]} and {name}")
        seen.setdefault(entry["unique_id"], name)
    if clashes:
        raise DuplicateDistrictId(
            f"{TSV_PATH.name}: districts share a unique_id: {'; '.join(clashes)}. Give each "
            "district its own id (state_id * 1000 + district_id for a new one).")


@lru_cache(maxsize=1)
def _tables() -> tuple[dict, dict]:
    """(by (state, district), by state) lookups built from the TSV."""
    by_pair: dict[tuple[str, str], dict] = {}
    by_state: dict[str, dict] = {}
    for state_key, entry in _all_entries():
        by_pair[(state_key, normalise(entry["district"]))] = entry
        by_state.setdefault(state_key, {"state": entry["state"], "state_id": entry["state_id"]})
    return by_pair, by_state


# Names a source spells differently from the master list. Only genuine
# synonyms for the same district belong here — a district that did not exist
# when the master was drawn must stay unmatched rather than be mapped to a
# neighbour.
DISTRICT_ALIASES = {
    "west jaintia hills": "Jaintia Hills",  # renamed in 2012, when East Jaintia Hills split off
    "cuddapah": "Y.S.R. (Cuddapah)",
    "ysr": "Y.S.R. (Cuddapah)",
    "ysr kadapa": "Y.S.R. (Cuddapah)",
    "dahod": "Dohad",
    "bagpat": "Baghpat",
    "ranga reddy": "Rangareddy",
    "barabanki": "Bara Banki",
    "siddharth nagar": "Siddharthnagar",
    "baloda bazar": "Balodabazar",
    "kaimur": "Kaimur (Bhabua)",
    "bhabua": "Kaimur (Bhabua)",
    "leh": "Leh (Ladakh)",
    "sant ravidas nagar": "Sant Ravidas Nagar (Bhadohi)",
    "bhadohi": "Sant Ravidas Nagar (Bhadohi)",
    "sri potti sriramulu nellore": "Sri Potti Sriramulu Nellore",
    "nellore": "Sri Potti Sriramulu Nellore",
    "bangalore urban": "Bangalore",
    "bengaluru": "Bangalore",
    "bangalore rural": "Bangalore (Rural)",
    "ahmadabad": "Ahmedabad",
    "bengaluru urban": "Bangalore",
    "bengaluru rural": "Bangalore (Rural)",
}


def _squash(name: str) -> str:
    """Normalised name with every separator removed: "Baloda Bazar" -> "balodabazar"."""
    return re.sub(r"[^a-z0-9]", "", normalise(name))


def is_summary_row(district: str) -> bool:
    """True for a report's own state-total row, which is not a district.

    HMIS writes the state total as "_Bihar" inside the state's own file.
    Matching it against the district list would either fail or, worse,
    match a same-named district.
    """
    return str(district).strip().startswith("_")


# A 2011 state since split: its old districts are now listed under the successor
# (Census 2011 has Hyderabad in Andhra Pradesh; the master has it in Telangana).
SUCCESSOR_STATES = {"andhra pradesh": ["Telangana"], "jammu and kashmir": ["Ladakh"]}


def _strict(name: str) -> str:
    """Like `normalise` but keeps words such as "Rural": "Bangalore" and
    "Bangalore (Rural)" are two districts, not one."""
    text = str(name).strip().lstrip("_").replace("&", " and ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text.lower())).strip()


@lru_cache(maxsize=1)
def _strict_pairs() -> dict[tuple[str, str], dict]:
    return {(state_key, _strict(entry["district"])): entry for state_key, entry in _all_entries()}


@lru_cache(maxsize=1)
def _ambiguous_keys() -> set[tuple[str, str]]:
    """Loose (normalised) names two master districts of one state share."""
    seen: dict[tuple[str, str], str] = {}
    clash = set()
    for state_key, entry in _all_entries():
        key = (state_key, normalise(entry["district"]))
        if key in seen and seen[key] != entry["district"]:
            clash.add(key)
        seen.setdefault(key, entry["district"])
    return clash


@lru_cache(maxsize=1)
def _squashed_aliases() -> dict[str, str]:
    return {_squash(k): v for k, v in DISTRICT_ALIASES.items()}


def _match_in_state(state_key: str, state: str, district: str) -> dict | None:
    by_pair, _ = _tables()
    strict = _strict_pairs()

    hit = strict.get((state_key, _strict(district)))
    if hit:
        return hit

    key = (state_key, normalise(district))
    if key not in _ambiguous_keys():
        hit = by_pair.get(key)
        if hit:
            return hit

    alias = (DISTRICT_ALIASES.get(_strict(district)) or DISTRICT_ALIASES.get(normalise(district))
             or _squashed_aliases().get(_squash(district)))
    if alias:
        hit = strict.get((state_key, _strict(alias))) or by_pair.get((state_key, normalise(alias)))
        if hit:
            return hit

    target = _squash(district)
    in_state = {d: v for (st, d), v in by_pair.items() if st == state_key}
    for name, entry in in_state.items():
        if _squash(name) == target:
            return entry

    # "South West" for "South West Delhi": the source drops the state suffix.
    suffixed = _squash(f"{district} {state}")
    for name, entry in in_state.items():
        if _squash(name) == suffixed:
            return entry

    # A parenthesised master name containing the source's shorter name.
    candidates = [e for n, e in in_state.items()
                  if target and target in _squash(n) and len(target) >= 5]
    if len(candidates) == 1:
        return candidates[0]
    # The source adds a bracketed old name: "Khargone (West Nimar)" is "Khargone".
    # (Never a general "contains" match: "East Jaintia Hills" is a newer district,
    # not "Jaintia Hills", and must stay unmatched.)
    bare = re.sub(r"\s*\([^)]*\)\s*", " ", str(district)).strip()
    if bare and bare != str(district).strip():
        return strict.get((state_key, _strict(bare))) or by_pair.get((state_key, normalise(bare)))
    return None


def lookup_district(state: str, district: str) -> dict | None:
    """Crosswalk row for a (state, district) pair, or None if unmatched.

    Tried in order, always scoped to the state: the exact name, the normalised
    name (unless two master districts share it), a known alias, the name with
    separators removed, then a master name that contains it or that it
    contains. A 2011 state that has since split is also searched under its
    successor. A district created after this master was drawn has no id and
    returns None — the caller must see that rather than get a wrong one.
    """
    if is_summary_row(district):
        return None
    state_name = canonical_state(state)
    state_key = normalise(state_name)
    hit = _match_in_state(state_key, state_name, district)
    if hit:
        return hit
    for successor in SUCCESSOR_STATES.get(state_key, []):
        hit = _match_in_state(normalise(canonical_state(successor)), successor, district)
        if hit:
            return hit
    return None


def find_district(district: str) -> list[dict]:
    """Every state's crosswalk row for a district name, for tables with no
    state column. Exact normalised name, a known alias, or the name with
    separators removed; never the loose "contains" match, which is only safe
    inside one state."""
    if is_summary_row(district):
        return []
    by_pair, _ = _tables()
    target = normalise(DISTRICT_ALIASES.get(normalise(district), district))
    squashed = _squash(target)
    if not squashed:
        return []
    return [entry for (_state, name), entry in by_pair.items()
            if name == target or _squash(name) == squashed]


def lookup_state(state: str) -> dict | None:
    """State name and id, or None."""
    _, by_state = _tables()
    return by_state.get(normalise(canonical_state(state)))


__all__ = ["find_district", "lookup_district", "lookup_state", "normalise", "canonical_state", "TSV_PATH"]
