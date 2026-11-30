"""web_raw: fill state_text / year_text for tables saved with one state or year for all rows.

New saves write the table's one state and year on every raw row
(`scraping.importer._raw_rows`); this fills the rows saved before that. Data
only, no schema change. Live feeds are left alone: their rows always carry both.

Revision ID: 311b56f1f847
Revises: 6dfe003176a7
Create Date: 2026-11-26
"""
from typing import Sequence, Union

from alembic import op

revision: str = '311b56f1f847'
down_revision: Union[str, None] = '6dfe003176a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (web_raw column, web_tables value, web_tables "from a column" setting)
FIELDS = (('state_text', 'state_name', 'state_column'), ('year_text', 'year', 'year_column'))
NOT_FEED = "COALESCE(t.kind, 'table') <> 'feed'"


def upgrade() -> None:
    for raw_col, value, from_column in FIELDS:
        op.execute(f"""
            UPDATE web_raw SET {raw_col} = (
                SELECT t.{value} FROM web_tables t WHERE t.id = web_raw.web_table_id)
            WHERE {raw_col} IS NULL AND web_table_id IN (
                SELECT t.id FROM web_tables t
                WHERE t.{from_column} IS NULL AND t.{value} IS NOT NULL AND {NOT_FEED})
        """)


def downgrade() -> None:
    # Before this revision these rows were always empty when the value was
    # picked for the whole table, so emptying them again restores that.
    for raw_col, _value, from_column in FIELDS:
        op.execute(f"""
            UPDATE web_raw SET {raw_col} = NULL
            WHERE web_table_id IN (
                SELECT t.id FROM web_tables t WHERE t.{from_column} IS NULL AND {NOT_FEED})
        """)
