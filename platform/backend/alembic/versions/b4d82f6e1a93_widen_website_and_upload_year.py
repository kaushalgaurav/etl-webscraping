"""widen the year column of Website and uploaded tables for part years ("2024 (till April)")

Revision ID: b4d82f6e1a93
Revises: e0c701367a2e
Create Date: 2026-12-15 12:00:00

Hand-written. `year` was VARCHAR(9) (just "2019-2020"); a part year is kept as written,
"2024 (till April)", which is longer. Widened to VARCHAR(40) on the six tables that hold it.
Downgrade narrows it back and fails if a longer year is stored (delete those tables first).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'b4d82f6e1a93'
down_revision: Union[str, Sequence[str], None] = 'e0c701367a2e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = {  # table -> nullable
    "web_tables": True, "web_clean": True, "web_master": False,
    "upload_tables": True, "upload_clean": True, "upload_master": False,
}


def _resize(old: int, new: int) -> None:
    for table, nullable in TABLES.items():
        with op.batch_alter_table(table) as batch:
            batch.alter_column("year", existing_type=sa.String(old), type_=sa.String(new),
                               existing_nullable=nullable)


def upgrade() -> None:
    _resize(9, 40)


def downgrade() -> None:
    _resize(40, 9)
