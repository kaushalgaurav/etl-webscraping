"""Partner scoping for the engine's tables.

Strict on purpose: a request with no partner sees only rows with no partner,
and a partner never sees another partner's rows or the unassigned ones.
"""
from sqlalchemy import ColumnElement


def partner_filter(column, partner_id: int | None) -> ColumnElement[bool]:
    return column.is_(None) if partner_id is None else column == partner_id
