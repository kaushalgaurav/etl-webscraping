"""Check the signed note Laravel puts on every call (spec 2026-12-16 §5).

contract: docs/superpowers/specs/2026-12-16-service-authentication-design.md §5
          (and docs/service-auth-contract.md for the Laravel team)
version: 1

Self-contained on purpose: this file imports nothing from `app`, only the standard library and
PyJWT/cryptography, and takes its settings as arguments. Surveypointmaster or Monitoring can take
it unchanged later and add only their own rules. It verifies; it never signs (only Laravel holds a
private key).
"""
from __future__ import annotations

import base64
import binascii
import time
from collections.abc import Mapping
from dataclasses import dataclass

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

ISSUER = "nimbli-portal"
ALGORITHM = "EdDSA"
MAX_LIFETIME = 120  # seconds between iat and exp, at most
LEEWAY = 30         # seconds of clock difference allowed

ROLES = ("user", "admin", "system")
ACCESS = ("view", "edit")
# PyJWT counts a null claim as missing, so survey/access (null for calls about no survey) are
# checked for presence in _caller instead.
_REQUIRED = ["iss", "aud", "sub", "role", "iat", "exp", "jti"]
_PRESENT = ("survey", "access")


@dataclass(frozen=True)
class Caller:
    """Who is asking, as Laravel's note says."""

    sub: str
    role: str
    survey: int | None
    access: str | None
    jti: str
    partner: int | None = None
    # The person's old id in the calling service, signed by the portal, for moving history once
    # (Nima's chats were stored under user names). Optional; never trusted from anywhere else.
    legacy_user: str | None = None
    # The sector the note is about (sector insights), instead of a survey: a note names one or
    # the other, and `access` is the person's access to whichever it names.
    sector: int | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class AuthError(Exception):
    """The note is missing, invalid or expired. `code` is auth_required | auth_invalid | auth_expired."""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def parse_public_keys(text: str) -> dict[str, Ed25519PublicKey]:
    """`kid:base64[,kid:base64]` → {kid: key}. Each key is the raw 32-byte Ed25519 public key."""
    keys: dict[str, Ed25519PublicKey] = {}
    for entry in (text or "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        kid, sep, b64 = entry.partition(":")
        if not sep or not kid.strip() or not b64.strip():
            raise ValueError("Each public key must be written as kid:base64.")
        try:
            keys[kid.strip()] = Ed25519PublicKey.from_public_bytes(
                base64.b64decode(b64.strip(), validate=True))
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"Public key '{kid.strip()}' is not a base64 Ed25519 key.") from exc
    return keys


def _invalid(detail: str) -> AuthError:
    return AuthError("auth_invalid", detail)


def verify(authorization: str | None, *, keys: Mapping[str, Ed25519PublicKey], audience: str,
           now: float | None = None) -> Caller:
    """The caller named by a valid `Authorization: Bearer <note>` header, else AuthError."""
    if not authorization:
        raise AuthError("auth_required", "This call needs a signed note from the portal.")
    scheme, _, token = authorization.partition(" ")
    if scheme != "Bearer" or not token.strip():
        raise _invalid("The note must be sent as 'Authorization: Bearer <note>'.")
    token = token.strip()
    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError as exc:
        raise _invalid("The note can't be read.") from exc
    if header.get("alg") != ALGORITHM:
        raise _invalid("The note is not signed the way the portal signs.")
    key = keys.get(header.get("kid"))
    if key is None:
        raise _invalid("The note is signed with a key this service doesn't know.")
    try:
        claims = jwt.decode(token, key, algorithms=[ALGORITHM], audience=audience, issuer=ISSUER,
                            options={"verify_exp": False, "verify_iat": False,
                                     "verify_nbf": False, "require": _REQUIRED})
    except jwt.InvalidTokenError as exc:
        raise _invalid("The note's signature or contents are not valid.") from exc

    now = time.time() if now is None else now
    iat, exp = claims["iat"], claims["exp"]
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (iat, exp)):
        raise _invalid("The note's times are not numbers.")
    if exp - iat > MAX_LIFETIME or exp < iat:
        raise _invalid(f"A note may be valid for at most {MAX_LIFETIME} seconds.")
    if iat > now + LEEWAY:
        raise _invalid("The note is dated in the future.")
    if exp + LEEWAY < now:
        raise AuthError("auth_expired", "The note has expired.")
    return _caller(claims)


def _caller(claims: dict) -> Caller:
    if any(k not in claims for k in _PRESENT):
        raise _invalid("The note must say its survey and access (null when about no survey).")
    sub, role, survey, access, jti = (claims[k] for k in ("sub", "role", "survey", "access", "jti"))
    if not isinstance(sub, str) or not sub:
        raise _invalid("The note doesn't name the person.")
    if role not in ROLES:
        raise _invalid("The note's role is not known.")
    if survey is not None and (not isinstance(survey, int) or isinstance(survey, bool)):
        raise _invalid("The note's survey must be a number.")
    sector = claims.get("sector")
    if sector is not None and (not isinstance(sector, int) or isinstance(sector, bool)):
        raise _invalid("The note's sector must be a number.")
    if sector is not None and survey is not None:
        raise _invalid("A note names a survey or a sector, not both.")
    if access is not None and access not in ACCESS:
        raise _invalid("The note's access must be view or edit.")
    if (survey is None and sector is None) != (access is None):
        raise _invalid("The note's survey (or sector) and access go together.")
    if role == "system" and survey is None and sector is None:
        raise _invalid("A system note must name its survey.")
    if not isinstance(jti, str) or not jti:
        raise _invalid("The note has no id.")
    legacy = claims.get("legacy_user")
    if legacy is not None and (not isinstance(legacy, str) or not 0 < len(legacy) <= 64):
        raise _invalid("The note's legacy_user must be text of at most 64 characters.")
    partner = claims.get("partner")
    if partner is not None and (not isinstance(partner, int) or isinstance(partner, bool)):
        raise _invalid("The note's partner must be a number.")
    return Caller(sub=sub, role=role, survey=survey, access=access, jti=jti, partner=partner,
                  legacy_user=legacy, sector=sector)
