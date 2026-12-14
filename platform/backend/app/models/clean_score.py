"""clean_scores: one row per Clean, with the data quality score before and after.

Written by every Census / HMIS / Website Clean that belongs to one survey (and
by Auto refresh's cleans, which go through the same code). Fetched Data reads
the latest per source. Spec: docs/superpowers/specs/2026-12-04-clean-quality-score-design.md.

`checks` holds the four checks as `cleaning.quality.score` returns them.
`partner_id` as in the newer tables: required, defaults to Nimbli's row.
"""
from sqlalchemy import JSON, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.partner import default_partner_id
from app.db.base import Base
from app.models.web_base import BIGINT_ID, WebTableBase


class CleanScore(WebTableBase, Base):
    __tablename__ = "clean_scores"

    partner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True,
                                            default=default_partner_id)
    survey_id: Mapped[int] = mapped_column(Integer, index=True)
    connector: Mapped[str] = mapped_column(String(16))  # census | hmis | web | upload
    web_table_id: Mapped[int | None] = mapped_column(
        BIGINT_ID, ForeignKey("web_tables.id", ondelete="CASCADE"), nullable=True, index=True)
    upload_table_id: Mapped[int | None] = mapped_column(
        BIGINT_ID, ForeignKey("upload_tables.id", ondelete="CASCADE"), nullable=True, index=True)
    score_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    score_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rows_before: Mapped[int] = mapped_column(Integer, default=0)
    rows_after: Mapped[int] = mapped_column(Integer, default=0)
    checks: Mapped[dict] = mapped_column(JSON, default=dict)
