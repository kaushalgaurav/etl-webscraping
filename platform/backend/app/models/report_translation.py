"""report_translations: every text a report was translated into, kept for reuse.

One row per (target language, kind, source text). `kind` is `sentence`, `label`
(an indicator or series name) or `place` (spelt in the script, not translated).
`origin` is `google` or `sarvam` (the service, stored only after the number check passed) or `person`
(corrected through PATCH /dashboard-report/translations/{id}; never overwritten).
Shared by every survey: the same English text reads the same in every report.
"""
from sqlalchemy import String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.web_base import WebTableBase


class ReportTranslation(WebTableBase, Base):
    __tablename__ = "report_translations"
    __table_args__ = (UniqueConstraint("target_language", "kind", "source_hash",
                                       name="uq_report_translations_text"),)

    source_language: Mapped[str] = mapped_column(String(8), default="en")
    target_language: Mapped[str] = mapped_column(String(8))
    kind: Mapped[str] = mapped_column(String(16))
    source_hash: Mapped[str] = mapped_column(String(64))
    source_text: Mapped[str] = mapped_column(Text)
    translated_text: Mapped[str] = mapped_column(Text)
    origin: Mapped[str] = mapped_column(String(16), default="sarvam")
