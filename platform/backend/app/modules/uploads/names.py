"""An uploaded file's name: cleaned before any use, and checked against what can be read."""
from __future__ import annotations

import unicodedata

from app.modules.scraping.files import FILE_EXTS

MAX_NAME = 120
_MAX_EXT = 16  # longer than this after the last dot is part of the name, not an extension
_PICTURES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".heic"}

PICTURES_MESSAGE = ("Pictures can't be read yet. Upload the spreadsheet, "
                    "or a PDF whose text can be selected.")


def _split(name: str) -> tuple[str, str]:
    """(stem, extension with its dot); no extension when there is no sensible one."""
    stem, dot, ext = name.rpartition(".")
    if not dot or not ext or len(ext) > _MAX_EXT:
        return name, ""
    return stem, "." + ext


def clean_name(raw: str | None) -> str:
    """The file's own name: no folders, no control characters, no leading dots, at most
    120 characters (the extension kept), "upload" when nothing is left."""
    base = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    base = "".join(ch for ch in base if unicodedata.category(ch) != "Cc")
    stem, ext = _split(base)
    stem = stem.lstrip(".").strip() or "upload"
    return stem[:MAX_NAME - len(ext)] + ext


def extension(name: str) -> str:
    return _split(name)[1].lower()


def kind_refusal(name: str) -> str | None:
    """Why this file can't be read, or None when the reader takes it."""
    ext = extension(name)
    if ext in FILE_EXTS:
        return None
    if ext in _PICTURES:
        return PICTURES_MESSAGE
    return f"{name}: this kind of file can't be read. Upload CSV, Excel, JSON, PDF, Word or ZIP."
