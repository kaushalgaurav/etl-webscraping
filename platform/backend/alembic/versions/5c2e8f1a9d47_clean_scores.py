"""clean_scores: the data quality score before and after each Clean

Revision ID: 5c2e8f1a9d47
Revises: 42103d6f5bfb
Create Date: 2026-12-08 12:00:00

Hand-written. One new table; nothing existing changes. Downgrade drops it.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '5c2e8f1a9d47'
down_revision: Union[str, Sequence[str], None] = '42103d6f5bfb'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BIGINT_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table('clean_scores',
    sa.Column('id', BIGINT_ID, autoincrement=True, nullable=False),
    sa.Column('external_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('partner_id', sa.Integer(), nullable=False),
    sa.Column('survey_id', sa.Integer(), nullable=False),
    sa.Column('connector', sa.String(length=16), nullable=False),
    sa.Column('web_table_id', BIGINT_ID, nullable=True),
    sa.Column('score_before', sa.Integer(), nullable=True),
    sa.Column('score_after', sa.Integer(), nullable=True),
    sa.Column('rows_before', sa.Integer(), nullable=False),
    sa.Column('rows_after', sa.Integer(), nullable=False),
    sa.Column('checks', sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(['web_table_id'], ['web_tables.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('external_id'),
    )
    op.create_index(op.f('ix_clean_scores_partner_id'), 'clean_scores', ['partner_id'], unique=False)
    op.create_index(op.f('ix_clean_scores_survey_id'), 'clean_scores', ['survey_id'], unique=False)
    op.create_index(op.f('ix_clean_scores_web_table_id'), 'clean_scores', ['web_table_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_clean_scores_web_table_id'), table_name='clean_scores')
    op.drop_index(op.f('ix_clean_scores_survey_id'), table_name='clean_scores')
    op.drop_index(op.f('ix_clean_scores_partner_id'), table_name='clean_scores')
    op.drop_table('clean_scores')
