"""sector insights: sec_sectors, sec_files, sec_values

Revision ID: c5d8e2a7f914
Revises: a6c3e9f1d28b
Create Date: 2026-12-22 12:00:00

Hand-written (autogenerate compares against the local database, which may be behind head).
Three new tables for sector insights (app/models/sectors.py; a build is an ordinary job, so it
has no table of its own); nothing existing changes. Downgrade drops them. Spec:
docs/superpowers/specs/2026-12-21-sector-insights-design.md §5.12.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c5d8e2a7f914'
down_revision: Union[str, Sequence[str], None] = 'a6c3e9f1d28b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BIGINT_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table('sec_sectors',
    sa.Column('id', BIGINT_ID, autoincrement=False, nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('topic', sa.String(length=60), nullable=True),
    sa.Column('partner_id', sa.Integer(), nullable=True),
    sa.Column('current_job_id', sa.String(length=16), nullable=True),
    sa.Column('last_job_id', sa.String(length=16), nullable=True),
    sa.Column('model', sa.JSON(), nullable=True),
    sa.Column('assistant_answers', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'))
    op.create_table('sec_files',
    sa.Column('id', BIGINT_ID, autoincrement=True, nullable=False),
    sa.Column('external_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('sector_id', sa.BigInteger(), nullable=False),
    sa.Column('upload_id', sa.String(length=36), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('size', sa.BigInteger(), nullable=False),
    sa.Column('storage', sa.String(length=8), nullable=False),
    sa.Column('bucket', sa.String(length=255), nullable=True),
    sa.Column('s3_key', sa.String(length=1024), nullable=True),
    sa.Column('local_path', sa.String(length=1024), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('read_result', sa.JSON(), nullable=True),
    sa.Column('uploaded_by', sa.String(length=64), nullable=True),
    sa.Column('uploaded_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('replaced_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('external_id'))
    op.create_index('ix_sec_files_sector_id', 'sec_files', ['sector_id'])
    op.create_index('ix_sec_files_upload_id', 'sec_files', ['upload_id'])
    op.create_table('sec_values',
    sa.Column('id', BIGINT_ID, autoincrement=True, nullable=False),
    sa.Column('job_id', sa.String(length=16), nullable=False),
    sa.Column('figure_key', sa.String(length=40), nullable=False),
    sa.Column('place', sa.Text(), nullable=False),
    sa.Column('period', sa.String(length=40), nullable=True),
    sa.Column('start_year', sa.Integer(), nullable=True),
    sa.Column('value', sa.Float(), nullable=False),
    sa.Column('low', sa.Float(), nullable=True),
    sa.Column('high', sa.Float(), nullable=True),
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('unusual', sa.Boolean(), nullable=False),
    sa.Column('source', sa.Text(), nullable=True),
    sa.Column('method', sa.String(length=20), nullable=True),
    sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_sec_values_job_figure_place', 'sec_values', ['job_id', 'figure_key', 'place'])


def downgrade() -> None:
    op.drop_index('ix_sec_values_job_figure_place', table_name='sec_values')
    op.drop_table('sec_values')
    op.drop_index('ix_sec_files_upload_id', table_name='sec_files')
    op.drop_index('ix_sec_files_sector_id', table_name='sec_files')
    op.drop_table('sec_files')
    op.drop_table('sec_sectors')
