"""Test-only notes: a throwaway Ed25519 pair made at import, and a signer playing Laravel.

Production code never signs; only Laravel holds a private key (spec §5, §6).
"""
from __future__ import annotations

import base64
import time
import uuid

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

PRIVATE = Ed25519PrivateKey.generate()
PUBLIC_B64 = base64.b64encode(PRIVATE.public_key().public_bytes(
    serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
KID = "test-1"
KEYS_SETTING = f"{KID}:{PUBLIC_B64}"

_UNSET = object()


def sign(*, sub="113", role="user", survey=636, access="view", aud="etl", iss="nimbli-portal",
         iat=None, exp=None, kid=KID, alg="EdDSA", key=None, jti=_UNSET, **extra) -> str:
    """A note as Laravel would make it. Pass a claim as None to send null; extra claims go in as is."""
    iat = int(time.time()) if iat is None else iat
    claims = {"iss": iss, "aud": aud, "sub": sub, "role": role, "survey": survey,
              "access": access, "iat": iat, "exp": iat + 60 if exp is None else exp,
              "jti": str(uuid.uuid4()) if jti is _UNSET else jti, **extra}
    claims = {k: v for k, v in claims.items() if v is not _DROP}
    return jwt.encode(claims, key or PRIVATE, algorithm=alg, headers={"kid": kid})


_DROP = object()
DROP = _DROP  # pass a claim as DROP to leave it out entirely


def bearer(**claims) -> dict:
    return {"Authorization": "Bearer " + sign(**claims)}
