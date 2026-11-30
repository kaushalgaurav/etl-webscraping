"""agent documents (assistant search)

Revision ID: b5d81f0c6e2a
Revises: a7c3e91b2d40
Create Date: 2026-11-25 12:00:00.000000

Written by hand (the database isn't at head, so autogenerate refuses).
On Postgres, if the `vector` extension is available it is enabled and an
`embedding vector(384)` column is added for semantic search; enabling an
extension may need a superuser. Without it (or on SQLite) the table has no
embedding column and the assistant uses keyword search.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b5d81f0c6e2a'
down_revision: Union[str, Sequence[str], None] = 'a7c3e91b2d40'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('agent_documents',
    sa.Column('id', sa.String(length=16), nullable=False),
    sa.Column('collection', sa.String(length=32), nullable=False),
    sa.Column('doc_key', sa.String(length=255), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('metadata', sa.JSON(), nullable=False),
    sa.Column('partner_id', sa.Integer(), nullable=True),
    sa.Column('survey_id', sa.Integer(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_agent_documents_lookup', 'agent_documents',
                    ['collection', 'partner_id', 'survey_id'], unique=False)
    op.create_index('uq_agent_documents_key', 'agent_documents',
                    ['collection', 'doc_key', sa.literal_column('coalesce(partner_id, 0)'),
                     sa.literal_column('coalesce(survey_id, 0)')], unique=True)

    bind = op.get_bind()
    if bind.dialect.name == 'postgresql':
        available = bind.execute(sa.text(
            "SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).first()
        if available:
            op.execute('CREATE EXTENSION IF NOT EXISTS vector')
            # No approximate (HNSW/IVF) index: it returns a fixed number of rows
            # before the collection/partner/survey filter, so scoped searches
            # could come back empty. An exact scan suits a few thousand rows.
            op.execute('ALTER TABLE agent_documents ADD COLUMN embedding vector(384)')


def downgrade() -> None:
    """Downgrade schema. (Leaves the `vector` extension installed.)"""
    op.drop_index('uq_agent_documents_key', table_name='agent_documents')
    op.drop_index('ix_agent_documents_lookup', table_name='agent_documents')
    op.drop_table('agent_documents')
