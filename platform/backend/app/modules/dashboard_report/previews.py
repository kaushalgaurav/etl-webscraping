"""Links to the design preview pictures for the report picker (GET /dashboard-report/designs).

The portal's browser loads them itself, so with a bucket they are signed S3 links: each
picture is uploaded once, under a name carrying its content hash (a rebuilt picture gets a
new name, so a year-long browser cache is safe), and a signed link is reused until
`_RENEW_BEFORE` before it expires, so the browser can keep the image between visits.
Without a bucket (local, test portal) the links point at our own route. A picture that is
missing or can't be uploaded is None: the picker then shows the colour swatches.
Spec: docs/superpowers/specs/2026-12-09-report-design-previews-design.md
"""
from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from app.core.config import settings
from app.modules.dashboard_report import designs, storage

log = logging.getLogger(__name__)

CACHE_CONTROL = "public, max-age=31536000, immutable"
_RENEW_BEFORE = timedelta(minutes=10)
# After an S3 failure the picker gets nulls at once for this long, instead of every call
# waiting on S3's timeouts again for all eight pictures.
_PAUSE_AFTER_FAILURE = timedelta(minutes=5)

_lock = threading.Lock()
_uploaded: set[str] = set()                       # S3 keys known to be in the bucket
_signed: dict[str, tuple[str, datetime]] = {}     # S3 key -> (link, expires)
_paused_until: list[datetime | None] = [None]     # S3 not tried again before this


def reset() -> None:
    """Forget what was uploaded and signed (tests; a new server process starts empty)."""
    with _lock:
        _uploaded.clear()
        _signed.clear()
        _paused_until[0] = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def s3_key(key: str, which: str, data: bytes) -> str:
    sha = hashlib.sha256(data).hexdigest()[:8]
    return f"{settings.reports_s3_prefix}designs/{key}/{which}-{sha}.png"


def _in_bucket(object_key: str) -> bool:
    """Whether S3 already has it. A key without s3:ListBucket gets 403, not 404, for a missing
    object; then the picture is simply uploaded (the same bytes under the same name)."""
    try:
        return storage.has_object(object_key)
    except storage.StorageError:
        return False


def _s3_link(key: str, which: str) -> tuple[str, datetime] | None:
    path = designs.preview_path(key, which)
    if path is None:
        return None
    object_key = s3_key(key, which, path.read_bytes())
    now = _now()
    with _lock:
        if object_key not in _uploaded:
            if not _in_bucket(object_key):
                storage.put_object(object_key, path.read_bytes(), "image/png", CACHE_CONTROL)
            _uploaded.add(object_key)
        signed = _signed.get(object_key)
        if signed is None or signed[1] - now <= _RENEW_BEFORE:
            seconds = settings.reports_preview_link_seconds
            signed = (storage.presign(object_key, seconds), now + timedelta(seconds=seconds))
            _signed[object_key] = signed
        return signed


def links(local_url: Callable[[str, str], str]) -> dict[str, dict]:
    """design key -> {"previews": {"cover": url|None, "page": url|None}, "expires_at": iso|None}."""
    out: dict[str, dict] = {}
    for key in designs.DESIGNS:
        urls: dict[str, str | None] = {}
        expiry: list[datetime] = []
        for which in designs.PREVIEWS:
            if not storage.configured():
                urls[which] = local_url(key, which) if designs.preview_path(key, which) else None
                continue
            paused = _paused_until[0]
            if paused is not None and _now() < paused:
                signed = None
            else:
                try:
                    signed = _s3_link(key, which)
                except Exception as exc:  # noqa: BLE001 - a preview must never break the picker
                    log.warning("Design preview %s/%s not available (S3 not tried again for %d min): %s",
                                key, which, _PAUSE_AFTER_FAILURE.seconds // 60, exc)
                    _paused_until[0] = _now() + _PAUSE_AFTER_FAILURE
                    signed = None
            urls[which] = signed[0] if signed else None
            if signed:
                expiry.append(signed[1])
        out[key] = {"previews": urls, "expires_at": min(expiry).isoformat() if expiry else None}
    return out
