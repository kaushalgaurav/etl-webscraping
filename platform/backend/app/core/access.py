"""The ETL backend's login check: one rule per endpoint, applied on every call.

Spec: docs/superpowers/specs/2026-12-16-service-authentication-design.md (§7.2–§7.7).

- app/core/service_auth.py checks Laravel's signed note (self-contained, reusable elsewhere);
- this module decides, from the endpoint's Rule and the note, whether the call may go on;
- app/core/access_rules.py holds the Rule of every endpoint; app/core/owners.py finds who owns
  an object named in the address or body.

Modes (settings.auth_mode): off = no checks; report = decide and log, never refuse; enforce =
refuse with {"detail", "code"}. Scheduled work and background jobs never come through here.
"""
from __future__ import annotations

import base64
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache

from email.message import Message

from fastapi import Depends, Request
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core import owners
from app.core.config import settings
from app.core.log import get_logger
from app.core.owners import Owner
from app.core.service_auth import AuthError, Caller, parse_public_keys, verify
from app.db.session import get_db

log = get_logger("app.access")


@dataclass(frozen=True)
class Rule:
    """What an endpoint asks of the note.

    kind: open | signed_in | survey | object | own | admin | list | sector
    access: view | edit (what the note's access must allow)
    obj, param: the owners kind of the object in the path, and the path parameter holding its key
    body_objects / query_objects: (field, owners kind) pairs; each named object must be the
        note's survey's (a field may hold one key or a list)
    admin_without_survey: a survey rule that, with no survey named, only an admin may call
    survey_if_named: a signed_in rule that still refuses a named survey other than the note's
    """

    kind: str
    access: str | None = None
    obj: str | None = None
    param: str | None = None
    body_objects: tuple[tuple[str, str], ...] = ()
    query_objects: tuple[tuple[str, str], ...] = ()
    admin_without_survey: bool = False
    survey_if_named: bool = False


OPEN = Rule("open")
SIGNED_IN = Rule("signed_in")
SIGNED_IN_SURVEY = Rule("signed_in", survey_if_named=True)
ADMIN = Rule("admin")
LIST = Rule("list", access="view")


def view(**kw) -> Rule:
    return Rule("survey", access="view", **kw)


def edit(**kw) -> Rule:
    return Rule("survey", access="edit", **kw)


def obj_view(kind: str, param: str, **kw) -> Rule:
    return Rule("object", access="view", obj=kind, param=param, **kw)


def obj_edit(kind: str, param: str, **kw) -> Rule:
    return Rule("object", access="edit", obj=kind, param=param, **kw)


def sector_view() -> Rule:
    """A sector insights call: the path's {sector_id} must be the note's sector."""
    return Rule("sector", access="view")


def sector_edit() -> Rule:
    return Rule("sector", access="edit")


def own(kind: str | None = None, param: str | None = None, access: str | None = None) -> Rule:
    return Rule("own", access=access, obj=kind, param=param)


@dataclass
class Facts:
    """What the request names: surveys (path, query, body) and objects."""

    surveys: set[int] = field(default_factory=set)
    path_object: tuple[str, str] | None = None
    other_objects: list[tuple[str, str]] = field(default_factory=list)
    sector: int | None = None


def decide(rule: Rule, caller: Caller, facts: Facts,
           lookup: Callable[[str, str], Owner]) -> str | None:
    """A refusal code, or None when the call may go on (spec §7.3). An object with no survey
    (older rows, §7.4) belongs to nobody's note: only an admin may reach it."""
    if rule.kind == "open" or caller.is_admin:
        return None
    if rule.kind == "admin":
        return "admin_only"
    if rule.kind == "sector":
        if facts.sector is None or caller.sector != facts.sector:
            return "sector_mismatch"
        return "edit_required" if rule.access == "edit" and caller.access != "edit" else None
    if rule.kind == "signed_in":
        if rule.survey_if_named and any(survey != caller.survey for survey in facts.surveys):
            return "survey_mismatch"
        return None
    if caller.role == "system" and rule.kind == "own":
        return "not_yours"
    if any(survey != caller.survey for survey in facts.surveys):
        return "survey_mismatch"
    if rule.kind in ("survey", "list") and not facts.surveys:
        if rule.admin_without_survey:
            return "admin_only"
        if rule.kind == "list" or caller.survey is None:
            return "survey_required"
    if rule.kind in ("object", "own") and facts.path_object:
        owner = lookup(*facts.path_object)
        if owner.found:
            if rule.kind == "object" and (owner.survey is None or owner.survey != caller.survey):
                return "survey_mismatch"
            if rule.kind == "own":
                if owner.user != caller.sub:
                    return "not_yours"
                if owner.survey is not None and caller.survey is not None and owner.survey != caller.survey:
                    return "survey_mismatch"
    for kind, key in facts.other_objects:
        owner = lookup(kind, key)
        if owner.found and (owner.survey is None or owner.survey != caller.survey):
            return "survey_mismatch"
    if rule.access == "edit" and caller.access != "edit":
        return "edit_required"
    return None


STATUS = {"auth_required": 401, "auth_invalid": 401, "auth_expired": 401,
          "auth_not_configured": 503, "access_unavailable": 503}
DETAILS = {
    "survey_mismatch": "This call is about a survey the portal didn't give access to.",
    "sector_mismatch": "This call is about a sector the portal didn't give access to.",
    "survey_required": "This call needs a survey.",
    "edit_required": "You can view this survey but not change it.",
    "admin_only": "Only an administrator can do this.",
    "not_yours": "This belongs to someone else.",
    "auth_not_configured": "Authentication is not configured on this server.",
    "access_unavailable": "Access can't be checked right now; try again later.",
}


class AccessDenied(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.status = STATUS.get(code, 403)
        self.code = code
        self.detail = detail


def access_denied_handler(_request: Request, exc: AccessDenied) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"detail": exc.detail, "code": exc.code})


def caller_of(request: Request) -> Caller | None:
    """The verified caller of this request (set in report and enforce mode), else None."""
    return getattr(request.state, "caller", None)


# The public key published with docs/service-auth-contract.md: its private half is in the repo,
# so a server must never trust it (anyone could make admin notes).
TEST_ONLY_PUBLIC_KEYS = frozenset({base64.b64decode("zf3SvRLvKr8xuWuY74QI5vKRy7B2iolkwVaxg8shu9I=")})


@lru_cache(maxsize=4)
def _keys(text: str) -> dict:
    try:
        keys = parse_public_keys(text)
    except ValueError:
        log.error("access PLATFORM_AUTH_PUBLIC_KEYS is malformed; every protected call is refused")
        return {}
    for entry in (text or "").split(","):
        kid, _, b64 = entry.strip().partition(":")
        if kid.strip() in keys and base64.b64decode(b64.strip()) in TEST_ONLY_PUBLIC_KEYS:  # bytes, any spelling
            keys.pop(kid.strip(), None)
            log.error("access key '%s' in PLATFORM_AUTH_PUBLIC_KEYS is the published test key; ignored",
                      kid.strip())
    return keys


def log_startup() -> None:
    """Say at startup when the check is off, or can't work (spec §7.2)."""
    if settings.auth_mode == "off":
        log.warning("access PLATFORM_AUTH_MODE=off: calls are not checked (local development only)")
    elif not _keys(settings.auth_public_keys or ""):
        log.error("access PLATFORM_AUTH_PUBLIC_KEYS is empty: every protected call answers 503 "
                  "(mode %s)", settings.auth_mode)


_INT = TypeAdapter(int)


def _survey_number(value) -> int | None:
    """The survey number the handler will see: Pydantic's own int parsing, so "+5", "5.0", 5.0 and
    true (= 1) count exactly as the handler reads them. Not a number at all → None (the handler
    answers 422)."""
    if value is None:
        return None
    try:
        return _INT.validate_python(value)
    except ValidationError:
        return None


def _is_json(content_type: str | None) -> bool:
    """FastAPI's own rule for parsing a body as JSON: no content type, or application/json or
    application/*+json in any case."""
    if not content_type:
        return True
    message = Message()
    message["content-type"] = content_type
    subtype = message.get_content_subtype()
    return message.get_content_maintype() == "application" and (subtype == "json" or subtype.endswith("+json"))


def _keys_in(value) -> list[str]:
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return [str(value)]
    if isinstance(value, list):
        return [str(v) for v in value if isinstance(v, (str, int)) and not isinstance(v, bool)]
    return []


async def _facts(request: Request, rule: Rule) -> Facts:
    found = Facts()
    named = [request.path_params.get("survey_id"), *request.query_params.getlist("survey_id")]
    body = {}
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and _is_json(request.headers.get("content-type")):
        try:
            body = await request.json()
        except ValueError:
            body = {}  # the handler answers 422
    if isinstance(body, dict):
        named.append(body.get("survey_id"))
        if isinstance(body.get("config"), dict):  # Auto refresh takes its survey from config
            named.append(body["config"].get("survey_id"))
    found.surveys = {n for n in map(_survey_number, named) if n is not None}
    found.sector = _survey_number(request.path_params.get("sector_id"))
    if rule.param and rule.obj and request.path_params.get(rule.param) is not None:
        found.path_object = (rule.obj, str(request.path_params[rule.param]))
    if isinstance(body, dict):
        for name, kind in rule.body_objects:
            found.other_objects += [(kind, key) for key in _keys_in(body.get(name))]
    for name, kind in rule.query_objects:
        found.other_objects += [(kind, key) for key in request.query_params.getlist(name)]
    return found


# Repeated bad notes from one address: one warning per window (spec §7.7).
_WINDOW = 60.0
_WARN_AT = 10
MAX_TRACKED = 1000  # addresses remembered at most; the oldest are forgotten first
_invalid: dict[str, deque] = {}
_warned_until: dict[str, float] = {}


def reset_counters() -> None:
    _invalid.clear()
    _warned_until.clear()


def _count_invalid(address: str) -> None:
    now = time.monotonic()
    if address not in _invalid:
        while len(_invalid) >= MAX_TRACKED:
            oldest = next(iter(_invalid))
            _invalid.pop(oldest)
            _warned_until.pop(oldest, None)
        _invalid[address] = deque()
    seen = _invalid[address]
    seen.append(now)
    while seen and seen[0] < now - _WINDOW:
        seen.popleft()
    if len(seen) >= _WARN_AT and _warned_until.get(address, 0) < now:
        _warned_until[address] = now + _WINDOW
        log.warning("access repeated auth_invalid from %s count=%d", address, len(seen))


def _address(request: Request) -> tuple[str, str]:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:  # Apache appends the real address last; earlier entries are the caller's own
        return forwarded.split(",")[-1].strip(), "apache"
    return (request.client.host if request.client else "?"), "local"


def make_check(rule_for: Callable[[str, str], Rule | None]):
    """The FastAPI dependency that applies `rule_for(method, route path)` to every call."""

    async def check(request: Request, db: Session = Depends(get_db)) -> None:
        request.state.caller = None
        mode = settings.auth_mode
        if mode == "off":
            return
        route = request.scope.get("route")
        path = getattr(route, "path", request.url.path)
        rule = rule_for(request.method, path) or ADMIN  # no rule: fail closed
        if rule.kind == "open":
            return
        caller, code, detail = None, None, None
        keys = _keys(settings.auth_public_keys or "")
        if not keys:
            code = "auth_not_configured"
        else:
            try:
                caller = verify(request.headers.get("authorization"), keys=keys,
                                audience=settings.auth_audience)
            except AuthError as exc:
                code, detail = exc.code, exc.detail
        if caller is not None:
            request.state.caller = caller
            found = await _facts(request, rule)
            try:
                code = decide(rule, caller, found, lambda kind, key: owners.lookup(db, kind, key))
            except Exception:  # noqa: BLE001 - a lookup that can't run must never become a 500
                log.exception("access owner lookup failed (%s %s)", request.method, path)
                try:
                    db.rollback()  # a failed query must not poison the session the handler uses
                except SQLAlchemyError:
                    pass
                code = "access_unavailable"
        address, via = _address(request)
        log.info("access decision=%s mode=%s method=%s path=%s sub=%s role=%s survey=%s access=%s "
                 "jti=%s via=%s ua=%s", code or "allowed", mode, request.method, path,
                 caller.sub if caller else "-", caller.role if caller else "-",
                 caller.survey if caller else "-", caller.access if caller else "-",
                 caller.jti if caller else "-", via, (request.headers.get("user-agent") or "-")[:40])
        if code == "auth_invalid":
            _count_invalid(address)
        if code and mode == "enforce":
            raise AccessDenied(code, detail or DETAILS.get(code, "Not allowed."))

    return check
