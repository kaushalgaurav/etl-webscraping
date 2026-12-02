"""The assistant's guess at names for feed figures the page check couldn't name.

It may only choose among the page's own chart titles and their column labels,
by number; anything else in its answer is dropped. The result is marked as a
guess ("how": "assistant") for the person to check at Save. No model, no key,
or an unusable answer: no guesses, and the Search carries on.
"""
import json
import logging
import re

from pydantic import BaseModel

from app.llm import client as llm_client
from app.llm.jsonreply import json_reply

log = logging.getLogger(__name__)
_PLACE_COLUMN = re.compile(r"^(states?|districts?|states?/uts?|state ?/ ?ut|name)$", re.I)

SYSTEM = (
    "You match the figures in a public dashboard's data feeds to the charts shown on that "
    "dashboard. Each chart is a numbered heading, often with its column labels (the place "
    "column first, then the figures). Each feed has a code name, its fields, a few example "
    "values and each field's total over all places; some fields are already named from the "
    "page.\n"
    "Work feed by feed. First find the chart the whole feed draws (table_heading): a chart "
    "whose figure columns match the feed's fields in number and meaning. A feed with one "
    "figure usually draws a single-figure chart; a feed with two figures plus a computed "
    "percentage usually draws a '% … Vs …' comparison chart, whose columns are the count, "
    "the base it is compared with (population, a registry total — the larger figure) and the "
    "percentage. The code name is a hint (an abbreviation of the chart's subject; 'Satur' "
    "means saturation, i.e. a percentage chart). Then, for each field, give that chart and "
    "the column that holds the field.\n"
    "Choose only from the numbered headings and their listed columns; never write your own "
    "titles. Use null when nothing fits."
)


class FieldGuess(BaseModel):
    heading: int | None = None
    column: str | None = None


class FeedGuess(BaseModel):
    id: int
    table_heading: int | None = None
    fields: dict[str, FieldGuess] = {}


class Guesses(BaseModel):
    feeds: list[FeedGuess] = []


def _ask(feeds: list[dict], headings: list[dict]) -> Guesses | None:
    payload = {
        "headings": [{"n": i, "title": h["title"], "columns": h["columns"]}
                     for i, h in enumerate(headings)],
        "feeds": [{"id": i, "code_name": f.get("name"), "level": f.get("level"),
                   "figure_count": len(f.get("indicators") or {}),
                   "totals": f.get("totals") or {},
                   "fields": {field: {"kind": kind, "examples": [
                       {"place": s.get("place"), "value": (s.get("values") or {}).get(field)}
                       for s in (f.get("sample") or [])]}
                       for field, kind in (f.get("indicators") or {}).items()
                       if field not in (f.get("labels") or {})},
                   "already_named": {k: v["name"] for k, v in (f.get("labels") or {}).items()}}
                  for i, f in enumerate(feeds)],
    }
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": json.dumps(payload, default=str)}]
    try:
        return json_reply(llm_client.get_client(), messages, Guesses, reasoning="medium",
                          purpose="feed_names", max_tokens=16000)
    except (llm_client.LlmUnavailable, ValueError) as exc:
        log.info("feed name guesses skipped: %s", exc)
        return None


def _column(heading: dict, column: str | None) -> str | None:
    if not column:
        return None
    match = next((c for c in heading["columns"] if c.lower() == column.strip().lower()), None)
    return None if match is None or _PLACE_COLUMN.match(match) else match


def guess(feeds: list[dict], headings: list[dict]) -> dict[int, dict]:
    """{feed index: {field: {name, how: "assistant"}}}; the feed's own name
    under the key "" when the assistant picked a table heading."""
    todo = [f for f in feeds if set(f.get("indicators") or {}) - set(f.get("labels") or {})]
    if not todo or not headings:
        return {}
    answer = _ask(feeds, headings)
    if answer is None:
        return {}
    out: dict[int, dict] = {}
    for g in answer.feeds:
        if not 0 <= g.id < len(feeds):
            continue
        feed = feeds[g.id]
        open_fields = set(feed.get("indicators") or {}) - set(feed.get("labels") or {})
        named = {}
        for field, fg in g.fields.items():
            if field not in open_fields or fg.heading is None or not 0 <= fg.heading < len(headings):
                continue
            heading = headings[fg.heading]
            column = _column(heading, fg.column)
            name = f"{column} — {heading['title']}" if column else heading["title"]
            named[field] = {"name": name, "how": "assistant"}
        if g.table_heading is not None and 0 <= g.table_heading < len(headings):
            named[""] = {"name": headings[g.table_heading]["title"], "how": "assistant"}
        if named:
            out[g.id] = named
    return out


def sensible_name(name: str | None, live: dict) -> bool:
    """False for a suggested table name that is one of the feed's own places
    ('RI BHOI'), a code ('6abcd623571ffbd17ec28680 data'), or a bare period
    label: the Search then falls back to the tab the feed was found under."""
    if not name or not name.strip():
        return False
    text = name.strip().lower()
    from app.constants import district_crosswalk
    dropped = {str(p).strip().lower() for p in live.get("dropped") or []}
    if text in dropped or district_crosswalk.find_district(name) or district_crosswalk.lookup_state(name):
        return False
    place_field = re.sub(r"[_\s]+", " ", str(live.get("place_field") or "")).strip().lower()
    if place_field and text == place_field:  # the feed's own place column ('MOTHER DISTRICT')
        return False
    if re.search(r"[0-9a-f]{16,}", text):
        return False
    if re.match(r"((1st|2nd|3rd|\d+th)\s+trimester|q[1-4])\b", text) or \
            re.fullmatch(r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*", text):
        return False
    return True


# Short forms common on Indian health dashboards, spelled out in figure names.
_WORDS = {"tri": "trimester", "reg": "registrations", "avg": "average", "del": "deliveries",
          "anc": "ANC", "pnc": "PNC", "ifa": "IFA", "tt": "TT", "hfr": "HFR", "hpr": "HPR",
          "abha": "ABHA", "opd": "OPD", "ipd": "IPD", "bp": "BP", "rbs": "RBS", "recepients": "recipients"}


def readable_field(field: str) -> str:
    """A feed field as words: 'AVG_ANC_1ST_TRI' -> 'Average ANC 1st trimester'.
    A technical name ('MEG_..._DETAILS-pregnancy_id-countdistinct') keeps only
    its last meaningful part."""
    text = str(field)
    if " " not in text and re.search(r"[-.]", text):
        parts = [p for p in re.split(r"[-.]", text) if p and not re.fullmatch(r"(count|countdistinct|doc_count|source)", p, re.I)]
        text = parts[-1] if parts else text
    words = [_WORDS.get(w.lower(), w.lower()) for w in re.split(r"[_\s]+", text) if w]
    out = " ".join(words)
    return out[:1].upper() + out[1:] if out else str(field)


def keep_sensible_figure_names(live: dict) -> None:
    """Drop the assistant's figure names that can't be right: one name given to
    several figures of the same feed (they'd collide when saved), a place, a
    code or period, or the feed's own place column. Those figures fall back to
    readable_field at Save. This applies to names read off the page too: a
    number on the page can match a total by chance (a district's chart bar)."""
    labels = live.get("labels") or {}
    names = [str(v.get("name") or "").strip().lower() for v in labels.values()]
    place = readable_field(live.get("place_field") or "").lower()
    for field, label in list(labels.items()):
        name = str(label.get("name") or "").strip()
        if names.count(name.lower()) > 1 or name.lower() == place or not sensible_name(name, live):
            del labels[field]
