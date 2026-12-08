"""The languages a report can be printed in.

English is the report as built. Any other language is translated by Google
Translate or Sarvam (`translation.py`), so it is offered only when
`GOOGLE_TRANSLATE_API_KEY` or `SARVAM_API_KEY` is set. Each language
needs a font for its script in `templates/assets/`: Hindi uses Devanagari
(Noto Sans Devanagari). Add a language here only with its font and after a
native speaker has read a sample report.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import inspect

from app.db.session import engine
from app.modules.dashboard_report import translation

ENGLISH = "en"


@dataclass(frozen=True)
class Language:
    code: str            # what the API takes: "en", "hi"
    name: str            # in its own script, for the picker
    english_name: str
    sarvam_code: str     # Sarvam's language code
    google_code: str     # Google Translate's language code

    def public(self) -> dict:
        return {"code": self.code, "name": self.name, "english_name": self.english_name}


LANGUAGES: dict[str, Language] = {
    "en": Language("en", "English", "English", "en-IN", "en"),
    "hi": Language("hi", "हिन्दी", "Hindi", "hi-IN", "hi"),
}


class LanguageError(ValueError):
    pass


MIGRATION = "42103d6f5bfb"
_table_seen = False


def _key_set() -> bool:
    return translation.provider() is not None


def _table_ready() -> bool:
    """report_translations exists (its migration is applied). Remembered once true."""
    global _table_seen
    if not _table_seen:
        try:
            _table_seen = inspect(engine).has_table("report_translations")
        except Exception:  # noqa: BLE001 - treated as not ready
            return False
    return _table_seen


def _translation_ready() -> bool:
    return _key_set() and _table_ready()


def available() -> list[Language]:
    return [lang for code, lang in LANGUAGES.items() if code == ENGLISH or _translation_ready()]


def public() -> list[dict]:
    return [lang.public() for lang in available()]


def check(code: str | None) -> Language:
    """The language for a request, or LanguageError saying why it can't be used."""
    code = (code or ENGLISH).strip().lower()
    if code not in LANGUAGES:
        raise LanguageError(f"Unknown language {code!r}; choose one of: {', '.join(LANGUAGES)}.")
    if code != ENGLISH and not _key_set():
        raise LanguageError(f"Reports in {LANGUAGES[code].english_name} need the translation service: "
                            f"set {translation.KEYS} on the server.")
    if code != ENGLISH and not _table_ready():
        raise LanguageError(f"Reports in {LANGUAGES[code].english_name} need the report_translations table: "
                            f"apply migration {MIGRATION} (alembic upgrade head).")
    return LANGUAGES[code]
