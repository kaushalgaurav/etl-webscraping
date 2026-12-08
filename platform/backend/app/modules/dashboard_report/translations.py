"""Report texts in another language: the stored memory first, then the translation
service (Google Translate or Sarvam, `translation.py`).

A translated text is used only when it carries exactly the numbers of its
English original, each with the same unit (`numbers_match`); otherwise the
English text stays and is counted in `Translator.kept_english`, so the report
can say so. A text that failed is remembered for the job (one call, one answer). Only checked
translations are stored (`report_translations`), and a person's correction is
never replaced. Places: states from the fixed list (`i18n`), others spelt in
the script by the service (Sarvam transliterates; Google translates the name on its
own, which spells it). `origin` records which service wrote a stored text.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import ReportTranslation
from app.models.web_base import parse_key
from app.modules.dashboard_report import i18n
from app.modules.dashboard_report.languages import ENGLISH, Language
from app.modules.dashboard_report.translation import MAX_CHARS, TranslationError

KINDS = ("sentence", "label", "place")
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_LETTER = re.compile(r"[A-Za-z]")
# A financial year written short or long (2023-24 = 2023-2024) reads as one value.
_FY = re.compile(r"\b((?:19|20)\d{2})\s*[-\u2010-\u2015\u2212/]\s*((?:19|20)?\d{2})\b")
# The unit right after a number, in English or Hindi: it must survive translation.
_UNITS = [(re.compile(unicodedata.normalize("NFC", p), re.IGNORECASE), unit) for p, unit in (
    (r"\s*(?:प्रतिशत\s*अंक|percentage\s+points?(?![a-z])|pts(?![a-z])|अंक)", "pts"),
    (r"\s*(?:%|प्रतिशत|per\s*cent(?![a-z]))", "%"),
    (r"\s*(?:करोड़|crores?(?![a-z])|cr(?![a-z]))", "Cr"),
    (r"\s*(?:लाख|lakhs?(?![a-z])|L(?![A-Za-z]))", "L"),
)]
# "(3rd of 36 states)" is sent as "(rank 3 of 36 states)": an ordinal written as a word
# in the translation would lose its digit and fail the check.
_RANK = re.compile(r"\b(\d+)(?:st|nd|rd|th) of (\d)")


def _fy(m: re.Match) -> str:
    start, end = m.group(1), m.group(2)[-2:]
    return f"{start}{end}" if int(end) == (int(start) + 1) % 100 else m.group(0)


def _numbers(text: str) -> list[tuple[float, str]]:
    text = _FY.sub(_fy, unicodedata.normalize("NFC", (text or "").translate(_DEVANAGARI_DIGITS)))
    out = []
    for m in _NUMBER.finditer(text):
        digits = m.group(0).rstrip(",").replace(",", "")
        if not digits:
            continue
        after = text[m.end():m.end() + 24]
        unit = next((u for pattern, u in _UNITS if pattern.match(after)), "")
        if unit == "L" and not re.match(r"\s*(?:लाख|lakh)", after, re.IGNORECASE) and \
                not re.match(r" L(?![A-Za-z])", after):
            unit = ""   # a capital L only means lakh right after "<number> "
        out.append((round(float(digits), 6), unit))
    return sorted(out)


def numbers_match(source: str, translated: str) -> bool:
    """Same numbers in both, each with the same unit (%, points, crore, lakh), read as
    values: 2.50 = 2.5, 1,438 = 1438, ४१ = 41, 2023-24 = 2023-2024. Signs don't count
    (Hindi says "a rise of 6.2%"); the order may change with the word order."""
    return _numbers(source) == _numbers(translated)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Translator:
    def __init__(self, db: Session, language: Language, client):
        self.db = db
        self.language = language
        self.client = client
        self._seen: dict[tuple[str, str], str] = {}
        self._failed: set[tuple[str, str]] = set()          # this job: never asked again
        self._failed_here: set[tuple[str, str]] = set()     # the current report

    def new_report(self) -> None:
        """One Translator serves a whole job; `kept_english` counts per report."""
        self._failed_here = set()

    @property
    def kept_english(self) -> int:
        return len(self._failed_here)

    def _keep_english(self, kind: str, source: str, text: str) -> str:
        self._failed.add((kind, source))
        self._failed_here.add((kind, source))
        return text

    @property
    def english(self) -> bool:
        return self.language.code == ENGLISH

    def text(self, text: str | None, kind: str = "sentence") -> str:
        if not text or self.english or not _LETTER.search(text):
            return text or ""
        source = text.strip()
        if (kind, source) in self._failed:
            return self._keep_english(kind, source, text)
        found = self._known(source, kind)
        if found is not None:
            return found
        sent = _RANK.sub(r"rank \1 of \2", source)
        if len(sent) > MAX_CHARS:
            return self._keep_english(kind, source, text)
        try:
            translated = (self.client.translate(sent, self.language) or "").strip()
        except TranslationError as exc:
            if exc.fatal:
                raise
            return self._keep_english(kind, source, text)
        if not translated or not numbers_match(source, translated):
            return self._keep_english(kind, source, text)
        return self._store(source, kind, translated)

    def place(self, name: str | None) -> str:
        if not name or self.english or not _LETTER.search(name):
            return name or ""
        source = name.strip()
        fixed = i18n.fixed_place(source, self.language.code)
        if fixed:
            return fixed
        if ("place", source) in self._failed:
            return self._keep_english("place", source, name)
        found = self._known(source, "place")
        if found is not None:
            return found
        try:
            spelt = (self.client.transliterate(source, self.language) or "").strip()
        except TranslationError as exc:
            if exc.fatal:
                raise
            return self._keep_english("place", source, name)
        if not spelt or not numbers_match(source, spelt):
            return self._keep_english("place", source, name)
        return self._store(source, "place", spelt)

    def _known(self, source: str, kind: str) -> str | None:
        if (kind, source) in self._seen:
            return self._seen[(kind, source)]
        row = (self.db.query(ReportTranslation)
               .filter_by(target_language=self.language.code, kind=kind, source_hash=_hash(source))
               .one_or_none())
        if row is None:
            return None
        self._seen[(kind, source)] = row.translated_text
        return row.translated_text

    def _store(self, source: str, kind: str, translated: str) -> str:
        self._seen[(kind, source)] = translated
        self.db.add(ReportTranslation(source_language=ENGLISH, target_language=self.language.code,
                                      kind=kind, source_hash=_hash(source), source_text=source,
                                      translated_text=translated,
                                      origin=getattr(self.client, "name", "sarvam")))
        try:
            self.db.commit()
        except IntegrityError:  # another report stored it first: keep theirs
            self.db.rollback()
            return self._known_fresh(source, kind) or translated
        return translated

    def _known_fresh(self, source: str, kind: str) -> str | None:
        self._seen.pop((kind, source), None)
        return self._known(source, kind)


def _public(row: ReportTranslation) -> dict:
    return {"id": row.key, "language": row.target_language, "kind": row.kind,
            "source_text": row.source_text, "text": row.translated_text, "origin": row.origin,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None}


def entries(db: Session, language: str, kind: str | None, q: str | None, limit: int) -> list[dict]:
    query = db.query(ReportTranslation).filter(ReportTranslation.target_language == language)
    if kind:
        query = query.filter(ReportTranslation.kind == kind)
    if q:
        like = f"%{q}%"
        query = query.filter(ReportTranslation.source_text.ilike(like)
                             | ReportTranslation.translated_text.ilike(like))
    return [_public(r) for r in query.order_by(ReportTranslation.source_text).limit(limit).all()]


def correct(db: Session, external_id: str, text: str) -> dict:
    """A person's wording; used from the next report on and never overwritten.
    ValueError when it doesn't carry the English text's numbers."""
    key = parse_key(external_id)
    row = db.query(ReportTranslation).filter_by(external_id=key).one_or_none() if key else None
    if row is None:
        raise LookupError("No such translation.")
    if not numbers_match(row.source_text, text):
        raise ValueError("The correction must keep the English text's numbers: "
                         + (", ".join(_NUMBER.findall(row.source_text)) or "none") + ".")
    row.translated_text = text.strip()
    row.origin = "person"
    db.commit()
    return _public(row)
