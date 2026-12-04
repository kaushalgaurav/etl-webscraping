"""drop notifications (removed 2026-12-02: the portal reads refresh runs instead)

Revision ID: a7c3e91d4b20
Revises: 311b56f1f847
Create Date: 2026-12-02 16:00:00

Deletes the `notifications` table and every message in it. Downgrade recreates
the empty table (the messages are not restored).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a7c3e91d4b20'
down_revision: Union[str, Sequence[str], None] = '311b56f1f847'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_index(op.f('ix_notifications_partner_id'), table_name='notifications')
    op.drop_table('notifications')


def downgrade() -> None:
    op.create_table('notifications',
    sa.Column('id', sa.String(length=16), nullable=False),
    sa.Column('partner_id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.String(length=64), nullable=True),
    sa.Column('kind', sa.String(length=32), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('link', sa.JSON(), nullable=True),
    sa.Column('read_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_notifications_partner_id'), 'notifications', ['partner_id'], unique=False)
