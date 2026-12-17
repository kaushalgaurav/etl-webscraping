"""widen metric_snapshots.period for part years ("2024-2025 (till 30th September 2024)")

Revision ID: a9e4c2f71d38
Revises: f3a91c7e2d54
Create Date: 2026-12-16 12:00:00

Hand-written. Auto refresh keeps each Website figure's value per year in
metric_snapshots.period, VARCHAR(32). Website and upload years are kept as written
since b4d82f6e1a93 and reach 40 characters, so the KPI step's insert failed on
Postgres for a long part year. Widened to VARCHAR(64). Downgrade narrows it back
and fails if a longer period is stored.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'a9e4c2f71d38'
down_revision: Union[str, Sequence[str], None] = 'f3a91c7e2d54'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _resize(old: int, new: int) -> None:
    with op.batch_alter_table("metric_snapshots") as batch:
        batch.alter_column("period", existing_type=sa.String(old), type_=sa.String(new),
                           existing_nullable=False)


def upgrade() -> None:
    _resize(32, 64)


def downgrade() -> None:
    _resize(64, 32)
