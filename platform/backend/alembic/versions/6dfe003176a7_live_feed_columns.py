"""live feed columns: web_tables kind/template/level/indicator_meta; level and as_of on
web_raw/web_clean/web_master; web_master.place_key replaces (unique_id) in its key.

Revision ID: 6dfe003176a7
Revises: b5d81f0c6e2a
Create Date: 2026-11-25

Hand-written (autogenerate refuses while the database is behind). Spec:
docs/superpowers/specs/2026-11-25-live-dashboard-sources-design.md §8.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '6dfe003176a7'
down_revision: Union[str, None] = 'b5d81f0c6e2a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LAYERS = ('web_raw', 'web_clean', 'web_master')


def upgrade() -> None:
    op.add_column('web_tables', sa.Column('kind', sa.String(length=8), server_default='table',
                                          nullable=False))
    op.add_column('web_tables', sa.Column('template', sa.JSON(), nullable=True))
    op.add_column('web_tables', sa.Column('level', sa.String(length=8), nullable=True))
    op.add_column('web_tables', sa.Column('indicator_meta', sa.JSON(), nullable=True))
    for table in LAYERS:
        op.add_column(table, sa.Column('level', sa.String(length=8), server_default='district',
                                       nullable=False))
        op.add_column(table, sa.Column('as_of', sa.DateTime(timezone=True), nullable=True))
    op.add_column('web_master', sa.Column('place_key', sa.String(length=32), nullable=True))
    op.execute("UPDATE web_master SET place_key = 'd:' || CAST(unique_id AS VARCHAR)")
    with op.batch_alter_table('web_master') as batch:
        batch.alter_column('place_key', existing_type=sa.String(length=32), nullable=False)
        batch.alter_column('unique_id', existing_type=sa.Integer(), nullable=True)
        batch.drop_constraint('uq_web_master_key', type_='unique')
        batch.create_unique_constraint('uq_web_master_place',
                                       ['web_table_id', 'place_key', 'year', 'indicator'])


def downgrade() -> None:
    # State-level rows have no district; they can't survive the old key.
    op.execute("DELETE FROM web_master WHERE unique_id IS NULL")
    with op.batch_alter_table('web_master') as batch:
        batch.drop_constraint('uq_web_master_place', type_='unique')
        batch.create_unique_constraint('uq_web_master_key',
                                       ['web_table_id', 'unique_id', 'year', 'indicator'])
        batch.alter_column('unique_id', existing_type=sa.Integer(), nullable=False)
        batch.drop_column('place_key')
    for table in LAYERS:
        op.drop_column(table, 'as_of')
        op.drop_column(table, 'level')
    for column in ('indicator_meta', 'level', 'template', 'kind'):
        op.drop_column('web_tables', column)
