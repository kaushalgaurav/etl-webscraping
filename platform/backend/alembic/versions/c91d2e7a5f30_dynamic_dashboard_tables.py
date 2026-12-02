"""dynamic dashboard tables: dash_figure_meta, dash_config, dash_prepare_runs, dash_column_keys

Revision ID: c91d2e7a5f30
Revises: a7c3e91d4b20
Create Date: 2026-12-02 18:00:00

Hand-written. Four new tables for the dynamic dashboard (/dashboards); nothing
existing changes. Downgrade drops them.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c91d2e7a5f30'
down_revision: Union[str, Sequence[str], None] = 'a7c3e91d4b20'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BIGINT_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def _base_columns() -> list:
    return [
        sa.Column('id', BIGINT_ID, autoincrement=True, nullable=False),
        sa.Column('external_id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('partner_id', sa.Integer(), nullable=False),
        sa.Column('survey_id', sa.Integer(), nullable=False),
    ]


def upgrade() -> None:
    op.create_table('dash_figure_meta',
    *_base_columns(),
    sa.Column('figure_key', sa.Text(), nullable=False),
    sa.Column('fingerprint', sa.String(length=64), nullable=True),
    sa.Column('label', sa.String(length=255), nullable=True),
    sa.Column('label_how', sa.String(length=16), nullable=True),
    sa.Column('direction', sa.String(length=16), nullable=True),
    sa.Column('direction_how', sa.String(length=16), nullable=True),
    sa.Column('theme', sa.String(length=120), nullable=True),
    sa.Column('theme_how', sa.String(length=16), nullable=True),
    sa.Column('kind', sa.String(length=16), nullable=True),
    sa.Column('kind_how', sa.String(length=16), nullable=True),
    sa.Column('step_order', sa.JSON(), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('external_id'),
    sa.UniqueConstraint('survey_id', 'figure_key', name='uq_dash_figure_meta_survey_key'),
    )
    op.create_index(op.f('ix_dash_figure_meta_partner_id'), 'dash_figure_meta', ['partner_id'], unique=False)
    op.create_index(op.f('ix_dash_figure_meta_survey_id'), 'dash_figure_meta', ['survey_id'], unique=False)

    op.create_table('dash_config',
    *_base_columns(),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('config', sa.JSON(), nullable=False),
    sa.Column('updated_by', sa.String(length=64), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('external_id'),
    sa.UniqueConstraint('survey_id'),
    )
    op.create_index(op.f('ix_dash_config_partner_id'), 'dash_config', ['partner_id'], unique=False)

    op.create_table('dash_prepare_runs',
    *_base_columns(),
    sa.Column('job_id', sa.String(length=64), nullable=True),
    sa.Column('merged_dataset_id', sa.String(length=16), nullable=True),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('profile', sa.JSON(), nullable=True),
    sa.Column('figures', sa.Integer(), nullable=False),
    sa.Column('ai_calls', sa.Integer(), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('external_id'),
    )
    op.create_index(op.f('ix_dash_prepare_runs_partner_id'), 'dash_prepare_runs', ['partner_id'], unique=False)
    op.create_index(op.f('ix_dash_prepare_runs_survey_id'), 'dash_prepare_runs', ['survey_id'], unique=False)

    op.create_table('dash_column_keys',
    *_base_columns(),
    sa.Column('merged_dataset_id', sa.String(length=16), nullable=True),
    sa.Column('keys', sa.JSON(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('external_id'),
    sa.UniqueConstraint('survey_id'),
    )
    op.create_index(op.f('ix_dash_column_keys_partner_id'), 'dash_column_keys', ['partner_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_dash_column_keys_partner_id'), table_name='dash_column_keys')
    op.drop_table('dash_column_keys')
    op.drop_index(op.f('ix_dash_prepare_runs_survey_id'), table_name='dash_prepare_runs')
    op.drop_index(op.f('ix_dash_prepare_runs_partner_id'), table_name='dash_prepare_runs')
    op.drop_table('dash_prepare_runs')
    op.drop_index(op.f('ix_dash_config_partner_id'), table_name='dash_config')
    op.drop_table('dash_config')
    op.drop_index(op.f('ix_dash_figure_meta_survey_id'), table_name='dash_figure_meta')
    op.drop_index(op.f('ix_dash_figure_meta_partner_id'), table_name='dash_figure_meta')
    op.drop_table('dash_figure_meta')
