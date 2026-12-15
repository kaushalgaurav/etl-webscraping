"""dash forecast tables: dash_forecast_runs, dash_forecasts

Revision ID: f3a91c7e2d54
Revises: b4d82f6e1a93
Create Date: 2026-12-15 12:00:00

Hand-written (autogenerate refuses while the local database is behind head).
Two new tables for predictive estimates (modules/forecast/); nothing existing
changes. Downgrade drops them.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f3a91c7e2d54'
down_revision: Union[str, Sequence[str], None] = 'b4d82f6e1a93'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BIGINT_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table('dash_forecast_runs',
    sa.Column('id', BIGINT_ID, autoincrement=True, nullable=False),
    sa.Column('external_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('partner_id', sa.Integer(), nullable=False),
    sa.Column('survey_id', sa.Integer(), nullable=False),
    sa.Column('job_id', sa.String(length=64), nullable=True),
    sa.Column('merged_dataset_id', sa.String(length=16), nullable=True),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('model', sa.String(length=120), nullable=True),
    sa.Column('counts', sa.JSON(), nullable=True),
    sa.Column('seconds', sa.Float(), nullable=True),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('external_id'),
    )
    op.create_index(op.f('ix_dash_forecast_runs_partner_id'), 'dash_forecast_runs', ['partner_id'], unique=False)
    op.create_index(op.f('ix_dash_forecast_runs_survey_id'), 'dash_forecast_runs', ['survey_id'], unique=False)

    op.create_table('dash_forecasts',
    sa.Column('id', BIGINT_ID, autoincrement=True, nullable=False),
    sa.Column('run_id', sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=False),
    sa.Column('survey_id', sa.Integer(), nullable=False),
    sa.Column('figure_key', sa.String(length=255), nullable=False),
    sa.Column('place_key', sa.String(length=255), nullable=False),
    sa.Column('freq', sa.String(length=8), nullable=False),
    sa.Column('history', sa.JSON(), nullable=False),
    sa.Column('target', sa.String(length=32), nullable=True),
    sa.Column('step', sa.Integer(), nullable=True),
    sa.Column('value', sa.Float(), nullable=True),
    sa.Column('low', sa.Float(), nullable=True),
    sa.Column('high', sa.Float(), nullable=True),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('reason', sa.String(length=32), nullable=True),
    sa.ForeignKeyConstraint(['run_id'], ['dash_forecast_runs.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_dash_forecasts_run_id'), 'dash_forecasts', ['run_id'], unique=False)
    op.create_index('ix_dash_forecasts_run_place', 'dash_forecasts', ['run_id', 'place_key'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_dash_forecasts_run_place', table_name='dash_forecasts')
    op.drop_index(op.f('ix_dash_forecasts_run_id'), table_name='dash_forecasts')
    op.drop_table('dash_forecasts')
    op.drop_index(op.f('ix_dash_forecast_runs_survey_id'), table_name='dash_forecast_runs')
    op.drop_index(op.f('ix_dash_forecast_runs_partner_id'), table_name='dash_forecast_runs')
    op.drop_table('dash_forecast_runs')
