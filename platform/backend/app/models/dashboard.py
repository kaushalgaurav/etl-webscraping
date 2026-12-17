"""Dynamic dashboard tables (prefix `dash_`: Alembic hides `dashboard_*` tables).

dash_figure_meta   what a figure means for one survey (label, direction, theme,
                   kind, funnel order), each with where it came from:
                   person | assistant (dictionary values are never stored).
dash_config        one dashboard config per survey (pins, hidden panels...).
dash_prepare_runs  each `dashboard_prepare` job after a merge.
dash_kpis          KPIs suggested for a survey, and the ones an admin added.
dash_forecast_runs / dash_forecasts  predictive estimates (modules/forecast/).
dash_column_keys   per survey, the merged Website columns of its latest merge ->
                   "<table external id>:<field>", recorded right after the merge so a
                   table renamed before the next merge keeps its settings.

`partner_id` as in the workflow tables: required, defaults to Nimbli's row.
"""
from datetime import datetime

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.partner import default_partner_id
from app.db.base import Base
from app.models.web_base import BIGINT_ID, WebTableBase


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


class DashKpi(WebTableBase, Base):
    """A KPI suggested for a survey (`suggested`), or one an admin added (`added`).

    numerator ÷ denominator × scale, both parts figures the survey merged. The parts
    are kept by stable key too (`web:<table external id>:<field>` for Website figures),
    so a renamed Website table keeps its added KPIs. Spec:
    docs/superpowers/specs/2026-12-09-kpi-suggestions-design.md
    """
    __tablename__ = "dash_kpis"

    partner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True,
                                            default=default_partner_id)
    survey_id: Mapped[int] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(16))           # suggested | added
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    name: Mapped[str] = mapped_column(String(120))
    definition: Mapped[str] = mapped_column(Text)
    why: Mapped[str | None] = mapped_column(Text, nullable=True)
    numerator: Mapped[str] = mapped_column(Text)
    denominator: Mapped[str] = mapped_column(Text)
    numerator_key: Mapped[str] = mapped_column(Text)
    denominator_key: Mapped[str] = mapped_column(Text)
    numerator_label: Mapped[str] = mapped_column(Text)
    denominator_label: Mapped[str] = mapped_column(Text)
    scale: Mapped[int] = mapped_column(Integer)
    unit: Mapped[str] = mapped_column(String(40))
    direction: Mapped[str] = mapped_column(String(16))
    theme: Mapped[str | None] = mapped_column(String(120), nullable=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    value_text: Mapped[str | None] = mapped_column(String(40), nullable=True)
    scope_text: Mapped[str | None] = mapped_column(String(255), nullable=True)
    added_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    added_by: Mapped[str | None] = mapped_column(String(64), nullable=True)


class DashTemplateMatch(WebTableBase, Base):
    """Which survey figure fills a Sambodhi template indicator (kpi_catalog.tsv id), and how.

    how: rule | assistant (written by job kpi_template_match, replaced on each run) or person
    (a correction, never overwritten). status: active, or rejected = "not this figure"
    (person only; no run matches the pair again). `figure_key` is the Dashboard's stable
    figure key, so a renamed Website / uploaded table keeps its matches. Spec:
    docs/superpowers/specs/2026-12-17-dynamic-kpis-design.md §5.4-5.6.
    """
    __tablename__ = "dash_template_matches"
    __table_args__ = (UniqueConstraint("survey_id", "indicator_id", "figure_key",
                                       name="uq_dash_template_matches_survey_indicator_figure"),)

    partner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True,
                                            default=default_partner_id)
    survey_id: Mapped[int] = mapped_column(Integer, index=True)
    indicator_id: Mapped[str] = mapped_column(String(120))
    figure_key: Mapped[str] = mapped_column(Text)
    how: Mapped[str] = mapped_column(String(16))                 # rule | assistant | person
    status: Mapped[str] = mapped_column(String(16), default="active")   # active | rejected
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    year_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(64), nullable=True)


class DashForecastRun(WebTableBase, Base):
    """One `dashboard_forecast` job: status queued|running|succeeded|partial|failed|unavailable."""
    __tablename__ = "dash_forecast_runs"

    partner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True,
                                            default=default_partner_id)
    survey_id: Mapped[int] = mapped_column(Integer, index=True)
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    merged_dataset_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    counts: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DashForecast(Base):
    """One estimate (or one refusal) for a figure at a place. Rows never leave the DB: plain id."""
    __tablename__ = "dash_forecasts"
    __table_args__ = (Index("ix_dash_forecasts_run_place", "run_id", "place_key"),)

    id: Mapped[int] = mapped_column(BIGINT_ID, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("dash_forecast_runs.id", ondelete="CASCADE"), index=True)
    survey_id: Mapped[int] = mapped_column(Integer)
    figure_key: Mapped[str] = mapped_column(String(255))
    place_key: Mapped[str] = mapped_column(String(255))
    freq: Mapped[str] = mapped_column(String(8))
    history: Mapped[list] = mapped_column(JSON, default=list)
    target: Mapped[str | None] = mapped_column(String(32), nullable=True)
    step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
