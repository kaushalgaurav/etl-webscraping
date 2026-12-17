"""dash_template_matches: survey figures matched to Sambodhi template indicators

Revision ID: a6c3e9f1d28b
Revises: b7e2d4a9c163
Create Date: 2026-12-17 12:00:00

Hand-written (autogenerate compares against the local database, which may be behind head).
One new table for the KPIs page's template view (modules/kpi/template_store.py); nothing
existing changes. Downgrade drops it. Spec:
docs/superpowers/specs/2026-12-17-dynamic-kpis-design.md §5.6.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a6c3e9f1d28b'
down_revision: Union[str, Sequence[str], None] = 'b7e2d4a9c163'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BIGINT_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table('dash_template_matches',
    sa.Column('id', BIGINT_ID, autoincrement=True, nullable=False),
    sa.Column('external_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('partner_id', sa.Integer(), nullable=False),
    sa.Column('survey_id', sa.Integer(), nullable=False),
    sa.Column('indicator_id', sa.String(length=120), nullable=False),
    sa.Column('figure_key', sa.Text(), nullable=False),
    sa.Column('how', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('evidence', sa.Text(), nullable=True),
    sa.Column('year_note', sa.String(length=255), nullable=True),
    sa.Column('fingerprint', sa.String(length=64), nullable=True),
    sa.Column('updated_by', sa.String(length=64), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('external_id'),
    sa.UniqueConstraint('survey_id', 'indicator_id', 'figure_key',
                        name='uq_dash_template_matches_survey_indicator_figure'),
    )
    op.create_index(op.f('ix_dash_template_matches_partner_id'), 'dash_template_matches', ['partner_id'], unique=False)
    op.create_index(op.f('ix_dash_template_matches_survey_id'), 'dash_template_matches', ['survey_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_dash_template_matches_survey_id'), table_name='dash_template_matches')
    op.drop_index(op.f('ix_dash_template_matches_partner_id'), table_name='dash_template_matches')
    op.drop_table('dash_template_matches')
