"""Census 2011 state codes (from the district master), the values a state
drill-down loops over. Telangana (36) is part of Andhra Pradesh in Census 2011."""
from functools import lru_cache

from app.constants import district_crosswalk


@lru_cache(maxsize=1)
def census_states() -> tuple[tuple[str, str], ...]:
    """((code, state name), ...) for codes 1..35."""
    import csv
    with open(district_crosswalk.TSV_PATH, encoding="utf-8") as fh:
        seen = {int(r["state_id"]): r["state"] for r in csv.DictReader(fh, delimiter="\t")}
    return tuple((str(code), name) for code, name in sorted(seen.items()) if code <= 35)
