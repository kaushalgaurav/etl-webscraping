"""Ask a feed again over plain HTTP, through the scraper's Fetcher (address
guard, pacing, size cap): token step first when the feed needs one, the state
code put where the template says, one fresh token and retry if it expired."""
import json
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.core.config import settings
from app.modules.live_feeds import detect
from app.modules.live_feeds.states import census_states
from app.modules.live_feeds.template import FeedTemplate, StateParam, state_key

MB = 1024 * 1024
TOKEN_ERRORS = {401, 403, 500}
PROBE_STATE = "10"  # Bihar: many districts, stable names


class ReplayError(Exception):
    """The feed could not be read this time."""


@dataclass
class FetchAll:
    default: object | None = None
    by_state: dict[str, object] = field(default_factory=dict)
    failed: list[str] = field(default_factory=list)


def _max_bytes() -> int:
    return settings.scrape_feed_mb * MB


def _get_token(template: FeedTemplate, fetcher) -> str:
    step = template.token
    got = fetcher.send(step.method, step.url, body=step.body, headers=step.headers,
                       max_bytes=_max_bytes())
    if got.status != 200:
        raise ReplayError(f"token request answered {got.status}")
    text = got.content.decode("utf-8-sig", "replace").strip()
    if step.where == "whole":
        return text.strip('"')
    node = json.loads(text)
    for key in step.where.lstrip("$").strip(".").split("."):
        node = node[key]
    return str(node)


def _with_state(template: FeedTemplate, code: str | None) -> tuple[str, str | None]:
    url, body = template.url, template.body
    param = template.state_param
    if code is None or param is None:
        return url, body
    if param.where == "body":
        data = json.loads(body or "{}")
        data[param.key] = code
        return url, json.dumps(data)
    parts = urlsplit(url)
    query = [(k, code if k == param.key else v) for k, v in parse_qsl(parts.query, keep_blank_values=True)]
    return urlunsplit(parts._replace(query=urlencode(query))), body


def fetch(template: FeedTemplate, fetcher, *, state_code: str | None = None,
          token: str | None = None) -> tuple[object, str | None]:
    """(parsed reply, token used)."""
    url, body = _with_state(template, state_code)
    for attempt in (0, 1):
        headers = dict(template.headers)
        if template.token:
            if token is None:
                token = _get_token(template, fetcher)
            headers[template.token.header] = f"{template.token.prefix}{token}"
        got = fetcher.send(template.method, url, body=body, headers=headers,
                           max_bytes=_max_bytes())
        if got.status == 200:
            try:
                return json.loads(got.content.decode("utf-8-sig")), token
            except ValueError as exc:
                raise ReplayError("the feed did not answer with JSON") from exc
        if template.token and attempt == 0 and got.status in TOKEN_ERRORS:
            token = None  # expired or refused: fetch a fresh one, once
            continue
        raise ReplayError(f"the feed answered {got.status}")
    raise ReplayError("the feed could not be read")


def fetch_all(template: FeedTemplate, fetcher, *, default: bool = True) -> FetchAll:
    """The default view (unless `default=False`), then every state when the feed
    drills down."""
    out = FetchAll()
    token = None
    if default:
        out.default, token = fetch(template, fetcher)
    if template.state_param:
        for code, _name in template.state_param.values:
            try:
                out.by_state[code], token = fetch(template, fetcher, state_code=code, token=token)
            except Exception:  # noqa: BLE001 — one state failing never stops the rest
                out.failed.append(code)
    return out


def verify_drill(template: FeedTemplate, fetcher) -> StateParam | None:
    """A state parameter when asking for Bihar returns Bihar's districts."""
    found = state_key(template.body, template.url)
    if found is None:
        return None
    param = StateParam(where=found[0], key=found[1], values=list(census_states()))
    try:
        payload, _ = fetch(template.model_copy(update={"state_param": param}), fetcher,
                           state_code=PROBE_STATE)
    except Exception:  # noqa: BLE001
        return None
    rows = detect.read_rows(payload, template.path, state_id=int(PROBE_STATE))
    return param if rows.level == "district" else None
