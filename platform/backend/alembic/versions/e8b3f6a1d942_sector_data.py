"""sector insights: each upload is its own data (sec_data)

Revision ID: e8b3f6a1d942
Revises: c5d8e2a7f914
Create Date: 2026-12-23 14:00:00

Hand-written. A sector used to be one dashboard built from all its files; now it holds any number of
data, each with its own files and dashboard. New table `sec_data`; `sec_files.data_id` says which
data a file belongs to. What is there is moved: each sector's files and current build become one data
named after its file, so its dashboard stays as it was. The build columns then leave `sec_sectors`.
Downgrade puts each sector's newest dashboard back on the sector; its other data's builds are lost
(their files stay). Spec: docs/superpowers/specs/2026-12-21-sector-insights-design.md §5.14.
"""
import uuid
from datetime import datetime, timezone
from pathlib import PurePath
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e8b3f6a1d942'
down_revision: Union[str, Sequence[str], None] = 'c5d8e2a7f914'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BIGINT_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")

sectors = sa.table('sec_sectors', sa.column('id', sa.BigInteger), sa.column('name', sa.String), sa.column('topic', sa.String),
                   sa.column('current_job_id', sa.String), sa.column('last_job_id', sa.String), sa.column('model', sa.JSON))
files = sa.table('sec_files', sa.column('id', sa.BigInteger), sa.column('sector_id', sa.BigInteger), sa.column('name', sa.String),
                 sa.column('status', sa.String), sa.column('data_id', sa.BigInteger))
data = sa.table('sec_data', sa.column('id', sa.BigInteger), sa.column('external_id', sa.Uuid), sa.column('sector_id', sa.BigInteger),
                sa.column('name', sa.String), sa.column('topic', sa.String), sa.column('current_job_id', sa.String),
                sa.column('last_job_id', sa.String), sa.column('model', sa.JSON(none_as_null=True)),
                sa.column('about', sa.JSON(none_as_null=True)), sa.column('deleted_at', sa.DateTime(timezone=True)),
                sa.column('created_at', sa.DateTime(timezone=True)), sa.column('updated_at', sa.DateTime(timezone=True)))


def _heading(names: list, sector_name: str) -> str:
    if not names:
        return sector_name
    first = " ".join(PurePath(names[0]).stem.replace("_", " ").split()) or names[0]
    return first[:180] + (f" and {len(names) - 1} more" if len(names) > 1 else "")


def _about(model) -> dict | None:
    s = (model or {}).get("summary")
    if not s:
        return None
    years = s.get("years") or {}
    return {"figures": s["figures"]["count"], "places": s["places"]["count"], "first": years.get("first"), "last": years.get("last")}


def upgrade() -> None:
    op.create_table('sec_data',
    sa.Column('id', BIGINT_ID, autoincrement=True, nullable=False),
    sa.Column('external_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('sector_id', sa.BigInteger(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('topic', sa.String(length=60), nullable=True),
    sa.Column('current_job_id', sa.String(length=16), nullable=True),
    sa.Column('last_job_id', sa.String(length=16), nullable=True),
    sa.Column('model', sa.JSON(), nullable=True),
    sa.Column('about', sa.JSON(), nullable=True),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('external_id'))
    op.create_index('ix_sec_data_sector_id', 'sec_data', ['sector_id'])
    op.add_column('sec_files', sa.Column('data_id', sa.BigInteger(), nullable=True))

    conn, now = op.get_bind(), datetime.now(timezone.utc)
    for s in conn.execute(sa.select(sectors)).mappings().all():
        mine = conn.execute(sa.select(files.c.name, files.c.status).where(files.c.sector_id == s['id']).order_by(files.c.id)).all()
        if not mine and not s['last_job_id']:
            continue                                     # a sector nobody uploaded to: nothing to move
        live = [n for n, status in mine if status == 'uploaded'] or list(dict.fromkeys(n for n, _status in mine))
        key = uuid.uuid4()
        conn.execute(data.insert().values(external_id=key, sector_id=s['id'], name=_heading(live, s['name']), topic=s['topic'],
                                          current_job_id=s['current_job_id'], last_job_id=s['last_job_id'], model=s['model'],
                                          about=_about(s['model']), created_at=now, updated_at=now))
        new = conn.execute(sa.select(data.c.id).where(data.c.external_id == key)).scalar_one()
        conn.execute(files.update().where(files.c.sector_id == s['id']).values(data_id=new))

    with op.batch_alter_table('sec_files') as t:
        t.alter_column('data_id', existing_type=sa.BigInteger(), nullable=False)
    op.create_index('ix_sec_files_data_id', 'sec_files', ['data_id'])
    with op.batch_alter_table('sec_sectors') as t:
        t.drop_column('current_job_id')
        t.drop_column('last_job_id')
        t.drop_column('model')


def downgrade() -> None:
    op.add_column('sec_sectors', sa.Column('current_job_id', sa.String(length=16), nullable=True))
    op.add_column('sec_sectors', sa.Column('last_job_id', sa.String(length=16), nullable=True))
    op.add_column('sec_sectors', sa.Column('model', sa.JSON(), nullable=True))
    conn = op.get_bind()
    rows = conn.execute(sa.select(data).where(data.c.deleted_at.is_(None)).order_by(data.c.id)).mappings().all()
    for d in rows:                                       # the newest one with a dashboard is written last
        if d['current_job_id']:
            conn.execute(sectors.update().where(sectors.c.id == d['sector_id']).values(
                current_job_id=d['current_job_id'], last_job_id=d['last_job_id'], model=d['model']))
    op.drop_index('ix_sec_files_data_id', table_name='sec_files')
    with op.batch_alter_table('sec_files') as t:
        t.drop_column('data_id')
    op.drop_index('ix_sec_data_sector_id', table_name='sec_data')
    op.drop_table('sec_data')
