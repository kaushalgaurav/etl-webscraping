"""Google Cloud Translation (Basic, v2), for reports in Indian languages.

One call, one string: `POST …/language/translate/v2`. Every number (with its ordinal
ending: 1st, 3rd; a financial year 2023-24 as one) is sent inside
`<span translate="no">`, so Google keeps the digits instead of writing "2 of 4" as
"चार में से दो" (which the number check would reject); the text goes as HTML for
that, and the spans and entities are taken off the answer. The key goes in the `x-goog-api-key` header, never in the
address, so it can't end up in a log line. Google v2 has no transliteration: a place
name sent on its own comes back spelt in the script (Patna → पटना); a wrong one can be
corrected through PATCH /dashboard-report/translations. Calls are paced to
`GOOGLE_TRANSLATE_RPM` per process; a rate limit or a busy server is retried with
backoff, anything else stops with a readable message.
"""
from __future__ import annotations

import html
import re
import threading
import time

import requests

from app.core.config import settings
from app.modules.dashboard_report.translation import MAX_CHARS, TranslationError

NAME = "google"
SOURCE = "en"
RETRY_STATUSES = {429, 500, 502, 503, 504}
TIMEOUT_SECONDS = 30
_NUMBER = re.compile(r"(?:19|20)\d{2}\s*[-\u2013]\s*\d{2,4}\b|\d[\d,]*(?:\.\d+)?(?:st|nd|rd|th)?\b")
_KEEP = '<span translate="no">{}</span>'
_TAG = re.compile(r"</?span[^>]*>")


def _protect(text: str) -> str:
    """Plain text → HTML with every number marked "don't translate"."""
    out, last = [], 0
    for m in _NUMBER.finditer(text):
        out.append(html.escape(text[last:m.start()], quote=False))
        out.append(_KEEP.format(html.escape(m.group(0), quote=False)))
        last = m.end()
    out.append(html.escape(text[last:], quote=False))
    return "".join(out)


_SPACE_BEFORE = re.compile(r"\s+(?=[%)\]।,.:;!?])")   # Google pads the kept spans with spaces
_SPACE_AFTER = re.compile(r"(?<=[(\[])\s+")


def _plain(answer: str) -> str:
    text = re.sub(r"\s{2,}", " ", html.unescape(_TAG.sub("", answer)))
    return _SPACE_AFTER.sub("", _SPACE_BEFORE.sub("", text)).strip()


def _code(target) -> str:
    """A Language (its Google code) or the code itself."""
    return target if isinstance(target, str) else target.google_code


class Client:
    name = NAME

    def __init__(self, api_key: str, base_url: str, rpm: int = 300, retries: int = 3, session=None):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.gap = 60.0 / max(int(rpm or 1), 1)
        self.retries = retries
        self.session = session or requests.Session()
        self._lock = threading.Lock()
        self._last = 0.0

    def translate(self, text: str, target) -> str:
        if len(text) > MAX_CHARS:
            raise TranslationError(f"Google Translate: text longer than {MAX_CHARS:,} characters.",
                                   fatal=False)
        body = {"q": _protect(text), "source": SOURCE, "target": _code(target), "format": "html"}
        try:
            return _plain(self._post(body)["data"]["translations"][0]["translatedText"])
        except (KeyError, IndexError, TypeError) as exc:
            raise TranslationError("Google Translate's answer had no translation.", fatal=False) from exc

    def transliterate(self, text: str, target) -> str:
        return self.translate(text, target)

    def _pace(self) -> None:
        with self._lock:
            wait = self._last + self.gap - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()

    def _post(self, body: dict) -> dict:
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
        for attempt in range(self.retries + 1):
            self._pace()
            try:
                reply = self.session.post(self.base_url, json=body, headers=headers,
                                          timeout=TIMEOUT_SECONDS)
            except requests.RequestException as exc:
                if attempt < self.retries:
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise TranslationError(f"Google Translate could not be reached: {type(exc).__name__}.") from exc
            if reply.status_code == 200:
                try:
                    return dict(reply.json())
                except (ValueError, TypeError) as exc:
                    raise TranslationError("Google Translate sent an answer that could not be read.") from exc
            if reply.status_code in RETRY_STATUSES and attempt < self.retries:
                time.sleep(2 ** (attempt + 1))
                continue
            raise _error(reply)
        raise TranslationError("Google Translate: no answer.")  # unreachable


def _detail(reply) -> str:
    try:
        return str((reply.json().get("error") or {}).get("message") or "")
    except (ValueError, AttributeError):
        return ""


def _error(reply) -> TranslationError:
    detail = _detail(reply)
    if "api key" in detail.lower() or reply.status_code == 401:
        return TranslationError("Google Translate: the API key was refused; check GOOGLE_TRANSLATE_API_KEY.")
    if reply.status_code == 403:
        # API not enabled, key restricted to other APIs, billing off, daily quota used up
        return TranslationError("Google Translate refused the request (403)"
                                + (f": {detail[:200]}" if detail else "."))
    if reply.status_code == 429:
        return TranslationError("Google Translate: still rate-limited after retries; try again in a few minutes.")
    message = f"Google Translate answered {reply.status_code}" + (f": {detail[:200]}" if detail else ".")
    return TranslationError(message, fatal=reply.status_code not in (400, 413))


def from_settings() -> Client:
    key = (settings.google_translate_api_key or "").strip()
    if not key:
        raise TranslationError("Translation needs GOOGLE_TRANSLATE_API_KEY on the server.")
    return Client(key, settings.google_translate_base_url, settings.google_translate_requests_per_minute)
