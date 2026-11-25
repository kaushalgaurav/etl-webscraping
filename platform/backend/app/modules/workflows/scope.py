"""Partner scoping for the engine's tables.

A partner sees only its own rows. A request with no partner is Nimbli's
(the default partner, `PLATFORM_DEFAULT_PARTNER_ID`).
"""
from sqlalchemy import ColumnElement

from app.core.partner import resolve_partner_id


def partner_filter(column, partner_id: int | None) -> ColumnElement[bool]:
    return column == resolve_partner_id(partner_id)
