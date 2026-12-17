"""Make a key pair for the signed notes Laravel sends (spec 2026-12-16 §5, §10).

    venv/bin/python scripts/make_service_keys.py [--kid etl-2026-12]

Prints three lines and writes nothing to disk:
  PLATFORM_AUTH_PUBLIC_KEYS=<kid>:<base64 raw public key>   → this backend's .env (public half)
  LARAVEL_PRIVATE_KEY=<base64 seed + public key, 64 bytes>  → Laravel only (firebase/php-jwt EdDSA)
  KID=<kid>                                                 → Laravel puts it in each note's header

Run it on the server, give the private key to Laravel only, and don't paste it anywhere else.
Rotation: make a new pair with a new kid, add its public key beside the old one
(`kid1:…,kid2:…`), switch Laravel, remove the old public key 10 minutes later.
"""
from __future__ import annotations

import argparse
import base64
from datetime import date

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def make_pair() -> tuple[str, str]:
    """(public base64, Laravel secret base64) in firebase/php-jwt's EdDSA formats."""
    private = Ed25519PrivateKey.generate()
    seed = private.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                 serialization.NoEncryption())
    public = private.public_key().public_bytes(serialization.Encoding.Raw,
                                               serialization.PublicFormat.Raw)
    return base64.b64encode(public).decode(), base64.b64encode(seed + public).decode()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--kid", default=f"etl-{date.today():%Y-%m}", help="Key name (default etl-YYYY-MM).")
    args = parser.parse_args()
    public, secret = make_pair()
    print(f"PLATFORM_AUTH_PUBLIC_KEYS={args.kid}:{public}")
    print(f"LARAVEL_PRIVATE_KEY={secret}")
    print(f"KID={args.kid}")


if __name__ == "__main__":
    main()
