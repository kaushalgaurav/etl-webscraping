"""Sarvam AI translation, for reports in Indian languages.

Two calls, one string each: `/translate` (sentences, names; `sarvam-translate:v1`,
formal, ordinary 0-9 digits so the number check can compare) and `/transliterate`
(place names: spelt in the script, not translated). Calls are paced to
`SARVAM_RPM` per process; a rate limit or a busy server is retried with backoff,
anything else stops with a readable message. The key is never logged.
"""
from __future__ import annotations

import threading
import time

import requests

from app.core.config import settings

MODEL = "sarvam-translate:v1"
SOURCE = "en-IN"
MAX_CHARS = 2000
RETRY_STATUSES = {429, 500, 502, 503, 504}
TIMEOUT_SECONDS = 30


class SarvamError(RuntimeError):
    """`fatal` = the service can't be used now (unreachable, key, credit, rate limit,
    server errors after retries): stop translating. Not fatal = this one text was refused."""

    def __init__(self, message: str, fatal: bool = True):
        super().__init__(message)
        self.fatal = fatal


class Client:
    def __init__(self, api_key: str, base_url: str, rpm: int = 60, retries: int = 3, session=None):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.gap = 60.0 / max(int(rpm or 1), 1)
        self.retries = retries
        self.session = session or requests.Session()
        self._lock = threading.Lock()
        self._last = 0.0

    def translate(self, text: str, target: str) -> str:
        if len(text) > MAX_CHARS:
            raise SarvamError(f"Sarvam: text longer than {MAX_CHARS:,} characters.")
        body = {"input": text, "source_language_code": SOURCE, "target_language_code": target,
                "model": MODEL, "mode": "formal", "numerals_format": "international"}
        return _field(self._post("translate", body), "translated_text")

    def transliterate(self, text: str, target: str) -> str:
        body = {"input": text, "source_language_code": SOURCE, "target_language_code": target,
                "numerals_format": "international"}
        return _field(self._post("transliterate", body), "transliterated_text")

    def _pace(self) -> None:
        with self._lock:
            wait = self._last + self.gap - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()

    def _post(self, path: str, body: dict) -> dict:
        headers = {"api-subscription-key": self.api_key, "Content-Type": "application/json"}
        for attempt in range(self.retries + 1):
            self._pace()
            try:
                reply = self.session.post(f"{self.base_url}/{path}", json=body, headers=headers,
                                          timeout=TIMEOUT_SECONDS)
            except requests.RequestException as exc:
                if attempt < self.retries:
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise SarvamError(f"Sarvam could not be reached: {type(exc).__name__}.") from exc
            if reply.status_code == 200:
                try:
                    return dict(reply.json())
                except (ValueError, TypeError) as exc:
                    raise SarvamError("Sarvam sent an answer that could not be read.") from exc
            if reply.status_code in RETRY_STATUSES and attempt < self.retries:
                time.sleep(2 ** (attempt + 1))
                continue
            raise SarvamError(_message(reply), fatal=reply.status_code not in (400, 413, 422))
        raise SarvamError("Sarvam: no answer.")  # unreachable


def _field(answer: dict, name: str) -> str:
    if not isinstance(answer.get(name), str):
        raise SarvamError(f"Sarvam's answer had no {name}.", fatal=False)
    return answer[name]


def _message(reply) -> str:
    if reply.status_code == 402:
        return "Sarvam: the credit balance is empty; top up the Sarvam account."
    if reply.status_code in (401, 403):
        return "Sarvam: the API key was refused; check SARVAM_API_KEY."
    if reply.status_code == 429:
        return "Sarvam: still rate-limited after retries; try again in a few minutes."
    try:
        detail = (reply.json().get("error") or {}).get("message") or ""
    except ValueError:
        detail = ""
    return f"Sarvam answered {reply.status_code}" + (f": {detail[:200]}" if detail else ".")


_client: Client | None = None


def set_client(client: Client | None) -> None:
    """Tests inject a fake here; None = build from settings on next use."""
    global _client
    _client = client


def get_client() -> Client:
    global _client
    if _client is None:
        key = (settings.sarvam_api_key or "").strip()
        if not key:
            raise SarvamError("Translation needs SARVAM_API_KEY on the server.")
        _client = Client(key, settings.sarvam_base_url, settings.sarvam_requests_per_minute)
    return _client
