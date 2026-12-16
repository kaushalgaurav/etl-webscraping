"""jobs, scrape_scans and upload_batches record their survey (survey_id)

Revision ID: b7e2d4a9c163
Revises: a9e4c2f71d38
Create Date: 2026-12-16 18:00:00

Hand-written. Apply with `alembic upgrade head`.

The login check (spec docs/superpowers/specs/2026-12-16-service-authentication-design.md §7.4)
compares the survey an object belongs to with the survey in Laravel's signed note. These three
tables had no survey column. Each gets a nullable, indexed survey_id, filled here for existing rows:
  - jobs: from result.request.survey_id when it is a whole number;
  - scrape_scans / upload_batches: from their saved scrape_import / upload_import job's survey.
Rows left empty (unsaved scans and batches expire within 24 h; jobs about no survey) can only be
opened by an admin. Downgrade drops the columns.
"""
import uuid
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'b7e2d4a9c163'
down_revision: Union[str, Sequence[str], None] = 'a9e4c2f71d38'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("jobs", "scrape_scans", "upload_batches")

_jobs = sa.table("jobs", sa.column("id", sa.String), sa.column("job_type", sa.String),
                 sa.column("result", sa.JSON), sa.column("survey_id", sa.Integer))
_scans = sa.table("scrape_scans", sa.column("external_id", sa.Uuid),
                  sa.column("survey_id", sa.Integer))
_batches = sa.table("upload_batches", sa.column("external_id", sa.Uuid),
                    sa.column("survey_id", sa.Integer))


def _whole_number(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _uuid(value) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def backfill(conn) -> dict[str, int]:
    """Fill survey_id on existing rows (done in Python, so it reads the same on Postgres and SQLite)."""
    counts = {name: 0 for name in TABLES}
    scans: dict[uuid.UUID, int] = {}
    batches: dict[uuid.UUID, int] = {}
    for job_id, job_type, result in conn.execute(sa.select(_jobs.c.id, _jobs.c.job_type, _jobs.c.result)):
        request = (result or {}).get("request") if isinstance(result, dict) else None
        survey = _whole_number((request or {}).get("survey_id"))
        if survey is None:
            continue
        conn.execute(_jobs.update().where(_jobs.c.id == job_id).values(survey_id=survey))
        counts["jobs"] += 1
        if job_type == "scrape_import" and (key := _uuid(request.get("scan_id"))):
            scans[key] = survey
        elif job_type == "upload_import" and (key := _uuid(request.get("upload_id"))):
            batches[key] = survey
    for table, found, name in ((_scans, scans, "scrape_scans"), (_batches, batches, "upload_batches")):
        for key, survey in found.items():
            done = conn.execute(table.update().where(table.c.external_id == key)
                                .values(survey_id=survey))
            counts[name] += done.rowcount or 0
    return counts


def upgrade() -> None:
    for name in TABLES:
        op.add_column(name, sa.Column("survey_id", sa.Integer(), nullable=True))
        op.create_index(f"ix_{name}_survey_id", name, ["survey_id"])
    backfill(op.get_bind())


def downgrade() -> None:
    for name in TABLES:
        op.drop_index(f"ix_{name}_survey_id", table_name=name)
        with op.batch_alter_table(name) as batch:
            batch.drop_column("survey_id")
