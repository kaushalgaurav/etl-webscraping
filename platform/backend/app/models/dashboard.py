"""Dynamic dashboard tables (prefix `dash_`: Alembic hides `dashboard_*` tables).

dash_figure_meta   what a figure means for one survey (label, direction, theme,
                   kind, funnel order), each with where it came from:
                   person | assistant (dictionary values are never stored).
dash_config        one dashboard config per survey (pins, hidden panels...).
dash_prepare_runs  each `dashboard_prepare` job after a merge.
dash_column_keys   per survey, the merged Website columns of its latest merge ->
                   "<table external id>:<field>", recorded right after the merge so a
                   table renamed before the next merge keeps its settings.

`partner_id` as in the workflow tables: required, defaults to Nimbli's row.
"""
from sqlalchemy import JSON, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.partner import default_partner_id
from app.db.base import Base
from app.models.web_base import WebTableBase


class DashFigureMeta(WebTableBase, Base):
    __tablename__ = "dash_figure_meta"
    __table_args__ = (UniqueConstraint("survey_id", "figure_key", name="uq_dash_figure_meta_survey_key"),)

    partner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True,
                                            default=default_partner_id)
    survey_id: Mapped[int] = mapped_column(Integer, index=True)
    figure_key: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    label_how: Mapped[str | None] = mapped_column(String(16), nullable=True)
    direction: Mapped[str | None] = mapped_column(String(16), nullable=True)
    direction_how: Mapped[str | None] = mapped_column(String(16), nullable=True)
    theme: Mapped[str | None] = mapped_column(String(120), nullable=True)
    theme_how: Mapped[str | None] = mapped_column(String(16), nullable=True)
    kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    kind_how: Mapped[str | None] = mapped_column(String(16), nullable=True)
    step_order: Mapped[list | None] = mapped_column(JSON, nullable=True)


class DashConfig(WebTableBase, Base):
    __tablename__ = "dash_config"

    partner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True,
                                            default=default_partner_id)
    survey_id: Mapped[int] = mapped_column(Integer, unique=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)


class DashPrepareRun(WebTableBase, Base):
    __tablename__ = "dash_prepare_runs"

    partner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True,
                                            default=default_partner_id)
    survey_id: Mapped[int] = mapped_column(Integer, index=True)
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    merged_dataset_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    profile: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    figures: Mapped[int] = mapped_column(Integer, default=0)
    ai_calls: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class DashColumnKeys(WebTableBase, Base):
    __tablename__ = "dash_column_keys"

    partner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True,
                                            default=default_partner_id)
    survey_id: Mapped[int] = mapped_column(Integer, unique=True)
    merged_dataset_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    keys: Mapped[dict] = mapped_column(JSON, default=dict)
