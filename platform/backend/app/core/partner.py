"""The default partner.

White-label partners share one deployment; every workflow and agent row
carries a `partner_id`. Nimbli has its own row in the partners table and is
the fallback: no partner given means Nimbli (`PLATFORM_DEFAULT_PARTNER_ID`).
"""
from app.core.config import settings


def default_partner_id() -> int:
    return settings.default_partner_id


def resolve_partner_id(partner_id: int | None) -> int:
    return default_partner_id() if partner_id is None else partner_id
