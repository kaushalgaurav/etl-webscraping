"""The note checker (spec §5): what passes, and every way a note is refused."""
import ast
import base64
import dataclasses
import json
import time
from pathlib import Path

import jwt
import pytest

from app.core.service_auth import AuthError, Caller, parse_public_keys, verify
from tests.auth import notes

KEYS = parse_public_keys(notes.KEYS_SETTING)
ROOT = Path(__file__).resolve().parents[2]


def check(token: str | None, *, raw: bool = False, now: float | None = None) -> Caller:
    header = token if raw else (None if token is None else f"Bearer {token}")
    return verify(header, keys=KEYS, audience="etl", now=now)


def refused(token, code: str, **kw) -> None:
    with pytest.raises(AuthError) as err:
        check(token, **kw)
    assert err.value.code == code
    assert err.value.detail


def test_good_note():
    caller = check(notes.sign(jti="j-1"))
    assert caller == Caller(sub="113", role="user", survey=636, access="view", jti="j-1")
    assert not caller.is_admin
    assert check(notes.sign(role="admin")).is_admin


def test_missing_header():
    refused(None, "auth_required")
    refused("", "auth_required", raw=True)


def test_basic_not_bearer():
    refused("Basic " + notes.sign(), "auth_invalid", raw=True)


def test_expired():
    now = int(time.time())
    refused(notes.sign(iat=now - 91, exp=now - 31), "auth_expired")


def test_clock_leeway_edges():
    now = int(time.time())
    assert check(notes.sign(iat=now + 29, exp=now + 89), now=now).sub == "113"
    refused(notes.sign(iat=now + 31, exp=now + 91), "auth_invalid", now=now)
    assert check(notes.sign(iat=now - 61, exp=now - 1), now=now).sub == "113"


def test_lifetime_over_120():
    now = int(time.time())
    refused(notes.sign(iat=now, exp=now + 121), "auth_invalid", now=now)


def test_wrong_audience():
    refused(notes.sign(aud="surveypoint"), "auth_invalid")


def test_wrong_issuer():
    refused(notes.sign(iss="someone-else"), "auth_invalid")


def test_unknown_kid():
    refused(notes.sign(kid="other"), "auth_invalid")


def test_tampered_claim():
    head, payload, sig = notes.sign().split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
    claims["survey"] = 5
    forged = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    refused(f"{head}.{forged}.{sig}", "auth_invalid")


def test_alg_none():
    def part(obj: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()
    now = int(time.time())
    claims = {"iss": "nimbli-portal", "aud": "etl", "sub": "1", "role": "admin", "survey": None,
              "access": None, "iat": now, "exp": now + 60, "jti": "x"}
    refused(f"{part({'alg': 'none', 'kid': notes.KID})}.{part(claims)}.", "auth_invalid")


def test_hs256_with_public_key_as_secret():
    now = int(time.time())
    claims = {"iss": "nimbli-portal", "aud": "etl", "sub": "1", "role": "admin", "survey": None,
              "access": None, "iat": now, "exp": now + 60, "jti": "x"}
    token = jwt.encode(claims, notes.PUBLIC_B64, algorithm="HS256", headers={"kid": notes.KID})
    refused(token, "auth_invalid")


@pytest.mark.parametrize("claims", [
    {"role": "root"},
    {"access": "edit", "survey": None},
    {"survey": 636, "access": None},
    {"role": "system", "survey": None, "access": None},
    {"jti": notes.DROP},
    {"sub": notes.DROP},
    {"survey": notes.DROP, "access": notes.DROP},
    {"survey": "636"},
    {"survey": True},
    {"access": "write"},
])
def test_bad_claims(claims):
    refused(notes.sign(**claims), "auth_invalid")


def test_note_without_survey():
    caller = check(notes.sign(survey=None, access=None))
    assert caller.survey is None and caller.access is None


def test_same_note_twice():
    token = notes.sign()
    assert check(token) == check(token)


def test_parse_public_keys():
    other = notes.PUBLIC_B64
    keys = parse_public_keys(f"a:{other}, b:{other}")
    assert set(keys) == {"a", "b"}
    assert parse_public_keys("") == {}
    assert parse_public_keys("  ") == {}
    with pytest.raises(ValueError):
        parse_public_keys("nokid")
    with pytest.raises(ValueError):
        parse_public_keys("a:not-base64!!")


def test_no_app_imports():
    allowed = {"__future__", "base64", "binascii", "dataclasses", "time", "typing",
               "collections.abc", "jwt"}
    tree = ast.parse((ROOT / "app/core/service_auth.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        for name in names:
            assert not name.startswith("app"), name
            assert name in allowed or name.startswith("cryptography"), name


def test_contract_vector():
    vector = json.loads((ROOT / "tests/auth/contract_vector.json").read_text())
    keys = parse_public_keys(f"{vector['kid']}:{vector['public_key']}")
    caller = verify(f"Bearer {vector['note']}", keys=keys, audience="etl", now=vector["now"])
    assert dataclasses.asdict(caller) == vector["caller"]
    doc = (ROOT / "docs/service-auth-contract.md").read_text()
    assert vector["note"] in doc
    assert vector["public_key"] in doc


def test_legacy_user_claim():
    assert check(notes.sign(legacy_user="lokesh.sa")).legacy_user == "lokesh.sa"
    assert check(notes.sign()).legacy_user is None
    refused(notes.sign(legacy_user=5), "auth_invalid")
    refused(notes.sign(legacy_user="x" * 65), "auth_invalid")
