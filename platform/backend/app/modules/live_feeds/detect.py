"""Read a feed reply into place rows: which field names the place, whether the
places are states or districts, which fields are figures, and what kind of
figure each is (a count that may be added up, a rate, or unknown).

Thresholds are 80%: a field is the place field when 80% of its values are
places, a field is a figure when 80% of its non-empty values are numbers.
Rows whose place matches nothing ("Not Yet Updated", "Total", a state formed
after 2011) are dropped and named, never guessed.
"""
import re
from dataclasses import dataclass, field

from app.constants import district_crosswalk
from app.modules.scraping.files import unwrap_rows
from app.modules.scraping.scoring import parse_number

THRESHOLD = 0.8
# A one-state site's own district list: districts formed after 2011 can't be
# matched, so half the names (and at least 3) matching one state's districts
# is enough. Meghalaya lists 11 districts; 6 existed in 2011.
ONE_STATE_SHARE = 0.5
ONE_STATE_MIN = 3
RATE_WORDS = re.compile(r"(%|percent|pct|rate|ratio|per[ _-]?(1000|100|lakh)|coverage|share)", re.I)


@dataclass
class FeedRows:
    place_field: str | None = None
    level: str | None = None  # "state" | "district" | None
    indicators: dict[str, str] = field(default_factory=dict)  # field -> count|rate|unknown
    rows: list[dict] = field(default_factory=list)  # {place_text, state_id, unique_id, values}
    dropped: list[str] = field(default_factory=list)
    state_id: int | None = None  # district rows of one state found without asking for it


def records_at(payload, path: str) -> list[dict]:
    """The list of records at a path like `$.list`, `$.data.items` or `$[0].rows`."""
    node = payload
    for part in re.findall(r"\.([^.\[\]]+)|\[(\d+)\]", path or "$"):
        key, index = part
        try:
            node = node[int(index)] if index else node[key]
        except (KeyError, IndexError, TypeError):
            return []
    if isinstance(node, dict):
        node = [node]
    return unwrap_rows([r for r in node if isinstance(r, dict)]) if isinstance(node, list) else []


def match_states(texts) -> dict[str, tuple[int, str]]:
    out = {}
    for text in texts:
        hit = district_crosswalk.lookup_state(str(text)) if text else None
        if hit:
            out[text] = (hit["state_id"], hit["state"])
    return out


def match_districts(texts, state_id: int) -> dict[str, int]:
    state = _state_name(state_id)
    out = {}
    for text in texts:
        hit = district_crosswalk.lookup_district(state, str(text)) if (state and text) else None
        if hit:
            out[text] = hit["unique_id"]
    return out


def one_state_districts(texts) -> tuple[int, dict[str, int]] | None:
    """(state id, {text: unique_id}) when the names are mostly one state's
    districts, as on a site run by one state; None otherwise."""
    names = list(dict.fromkeys(t for t in texts if t and not district_crosswalk.is_summary_row(str(t))))
    if not names:
        return None
    votes: dict[int, dict[str, int]] = {}
    for text in names:
        for entry in district_crosswalk.find_district(str(text)):
            votes.setdefault(entry["state_id"], {})[text] = entry["unique_id"]
    if not votes:
        return None
    state_id, matches = max(votes.items(), key=lambda kv: len(kv[1]))
    if len(matches) < ONE_STATE_MIN or len(matches) / len(names) < ONE_STATE_SHARE:
        return None
    return state_id, matches


def _state_name(state_id: int) -> str | None:
    from app.modules.live_feeds.states import census_states
    return dict(census_states()).get(str(state_id))


def kind_of(name: str, values: list[float]) -> str:
    if RATE_WORDS.search(name or ""):
        return "rate"
    nums = [v for v in values if v is not None]
    if not nums:
        return "unknown"
    if all(v >= 0 and float(v).is_integer() for v in nums):
        return "count"
    if all(0 <= v <= 100 for v in nums):
        return "rate"
    return "unknown"


def _text_fields(records: list[dict]) -> list[str]:
    keys = dict.fromkeys(k for r in records for k in r)
    return [k for k in keys if any(isinstance(r.get(k), str) and r.get(k).strip()
                                   and parse_number(r.get(k)) is None for r in records)]


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def _without_copies(records: list[dict], figures: dict[str, list]) -> dict[str, list]:
    """Figures minus copies and bookkeeping. Some dashboards (ViewZen) send each
    number twice, under a readable name and under a code like '0bf463c9-…', plus
    a search engine's `doc_count`: keep one field per identical column of values,
    the readable name first, and drop `doc_count` when real figures remain."""
    def rank(name: str):
        return (bool(_UUID.fullmatch(name)), name.lower().endswith("doc_count"), len(name))

    kept: dict[tuple, str] = {}
    for name in sorted(figures, key=rank):
        column = tuple(parse_number(r.get(name)) for r in records)
        if column not in kept:
            kept[column] = name
    names = set(kept.values())
    real = [n for n in names if not n.lower().endswith("doc_count")]
    if real:
        names = set(real)
    return {n: v for n, v in figures.items() if n in names}


def looks_like_codes(rows: list[dict], indicators: dict[str, str]) -> bool:
    """Every figure is a run of distinct small whole numbers (1, 2, … 36): the
    site's own list of place codes (a drop-down), not data."""
    if not indicators or len(rows) < 10:
        return False
    for field in indicators:
        values = [r["values"].get(field) for r in rows]
        if any(not isinstance(v, (int, float)) or v != int(v) or v < 0 for v in values):
            return False
        if len(set(values)) != len(values) or max(values) > 99:
            return False
        if max(values) - min(values) + 1 > 1.5 * len(values):
            return False
    return True


def read_rows(payload, path: str, *, state_id: int | None,
              force: str | None = None) -> FeedRows:
    """`force="district"`: the reply is known to list one state's districts (the
    drill-down was verified), so its matched districts are kept however many of
    its places are districts formed after 2011."""
    records = records_at(payload, path)
    out = FeedRows()
    if not records:
        return out
    best = None  # (share, field, level, matches)
    for name in _text_fields(records):
        texts = [str(r.get(name)).strip() for r in records if str(r.get(name) or "").strip()]
        if not texts:
            continue
        states = match_states(texts)
        candidates = [] if force == "district" else [(len(states) / len(texts), name, "state", states)]
        if state_id is not None:
            districts = match_districts(texts, state_id)
            # A forced district reply still has to look like districts, not a state list.
            if force != "district" or len(districts) > len(states):
                candidates.append((len(districts) / len(texts), name, "district", districts))
        for cand in candidates:
            if best is None or cand[0] > best[0]:
                best = cand
    if (best is None or best[0] < THRESHOLD) and state_id is None and force is None:
        # Not a state list: maybe one state's own districts (a state's dashboard).
        for name in _text_fields(records):
            texts = [str(r.get(name)).strip() for r in records if str(r.get(name) or "").strip()]
            found = one_state_districts(texts)
            if found is not None:
                state_id = found[0]
                best = (1.0, name, "district", found[1])
                out.state_id = state_id
                break
    if best is None or best[0] < (THRESHOLD if force is None else 1e-9):
        return out
    _, place, level, matches = best
    out.place_field, out.level = place, level

    figures = {}
    for name in dict.fromkeys(k for r in records for k in r):
        if name == place:
            continue
        raw = [r.get(name) for r in records]
        filled = [v for v in raw if v is not None and str(v).strip() != ""]
        if not filled:
            continue
        nums = [parse_number(v) for v in filled]
        if sum(n is not None for n in nums) / len(filled) >= THRESHOLD:
            figures[name] = [n for n in nums if n is not None]
    out.indicators = {name: kind_of(name, vals) for name, vals in _without_copies(records, figures).items()}

    for r in records:
        text = str(r.get(place) or "").strip()
        if text not in matches:
            if text:
                out.dropped.append(text)
            continue
        if level == "state":
            sid, uid = matches[text][0], None
        else:
            sid, uid = state_id, matches[text]
        out.rows.append({"place_text": text, "state_id": sid, "unique_id": uid,
                         "values": {n: parse_number(r.get(n)) for n in out.indicators}})
    return out
