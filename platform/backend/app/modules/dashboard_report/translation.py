"""Which translation service the reports use, and what both have in common.

Google Cloud Translation (`google_translate.py`, `GOOGLE_TRANSLATE_API_KEY`) is used
when its key is set, otherwise Sarvam (`sarvam.py`, `SARVAM_API_KEY`). No key = reports
in English only. Both clients have the same two calls, `translate(text, language)` and
`transliterate(name, language)`, and raise `TranslationError`; every answer still goes
through the number check in `translations.py`, whichever service wrote it.
"""
from __future__ import annotations

from app.core.config import settings

MAX_CHARS = 2000   # longer texts stay English (report sentences are far shorter)
KEYS = "GOOGLE_TRANSLATE_API_KEY (or SARVAM_API_KEY)"


class TranslationError(RuntimeError):
    """`fatal` = the service can't be used now (unreachable, key, credit, quota, rate limit,
    server errors after retries): stop translating. Not fatal = this one text was refused."""

    def __init__(self, message: str, fatal: bool = True):
        super().__init__(message)
        self.fatal = fatal


def provider() -> str | None:
    """"google", "sarvam" or None (no key set)."""
    if (settings.google_translate_api_key or "").strip():
        return "google"
    if (settings.sarvam_api_key or "").strip():
        return "sarvam"
    return None


_client = None


def set_client(client) -> None:
    """Tests inject a fake here; None = build from settings on next use."""
    global _client
    _client = client


def get_client():
    global _client
    if _client is None:
        name = provider()
        if name == "google":
            from app.modules.dashboard_report import google_translate
            _client = google_translate.from_settings()
        elif name == "sarvam":
            from app.modules.dashboard_report import sarvam
            _client = sarvam.from_settings()
        else:
            raise TranslationError(f"Translation needs {KEYS} on the server.")
    return _client
