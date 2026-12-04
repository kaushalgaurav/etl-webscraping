"""During a Search: what a feed table is as a live source (level, figures,
whether it drills down to districts) and its replay template, checked by
actually replaying it through the scan's Fetcher."""
import json
import re
from urllib.parse import urlsplit

from app.modules.live_feeds import detect, labels, replay
from app.modules.live_feeds.template import FeedTemplate, RecordedCall, learn


def feed_name(template: FeedTemplate) -> str:
    """`healthstatewise HITS`: the address's last meaningful part plus the body's type."""
    parts = [p for p in urlsplit(template.url).path.split("/") if p]
    words = [p for p in parts if not re.fullmatch(r"v?\d+(\.\d+)*", p, re.I)]  # skip "1.0", "v2"
    name = words[-1] if words else urlsplit(template.url).hostname or "feed"
    if len(words) >= 2 and name.lower() in ("trend", "count", "list", "data"):
        name = f"{words[-2]} {name}"
    try:
        kind = (json.loads(template.body or "{}") or {}).get("type")
    except ValueError:
        kind = None
    return f"{name} {kind}".strip() if isinstance(kind, str) and kind else name


def summary(name: str, level: str, places: int, drill: bool) -> str:
    unit = "states" if level == "state" else "districts"
    text = f"{name} — {places} {unit}"
    if drill:
        text += " · goes to district level"
    return text + " · as of each refresh"


def describe(locator: dict, payload, calls: list[RecordedCall], fetcher,
             numbers: list[labels.PageNumber] | None = None) -> dict | None:
    """`signals["live"]` for a feed table, or None when its rows aren't places."""
    rows = detect.read_rows(payload, locator.get("path") or "$", state_id=None)
    if rows.level is None:
        return None
    template = learn(locator, calls)
    if rows.state_id is not None:  # one state's own districts: remember the state
        template = template.model_copy(update={"state_id": rows.state_id})
    if template.replay == "http":
        try:
            replay.fetch(template, fetcher)
        except Exception:  # noqa: BLE001 — a feed we can't ask again directly
            template = template.model_copy(update={"replay": "browser"})
    drill = False
    if template.replay == "http" and rows.level == "state":
        param = replay.verify_drill(template, fetcher)
        if param is not None:
            template = template.model_copy(update={"state_param": param})
            drill = True
    name = feed_name(template)
    return {"template": template.model_dump(mode="json"), "level": rows.level,
            "place_field": rows.place_field, "indicators": rows.indicators, "drill": drill,
            "rows": len(rows.rows), "dropped": rows.dropped, "name": name,
            "code_list": detect.looks_like_codes(rows.rows, rows.indicators),
            "totals": {f: sum(v for v in (r["values"].get(f) for r in rows.rows)
                              if isinstance(v, (int, float))) for f in rows.indicators},
            "labels": labels.match_totals(rows.indicators, rows.rows, numbers or []),
            "sample": [{"place": r["place_text"], "values": r["values"]} for r in rows.rows[:3]],
            "summary": summary(name, rows.level, len(rows.rows), drill)}
