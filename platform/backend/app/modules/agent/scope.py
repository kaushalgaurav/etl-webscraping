"""Who is asking and about what. Comes from the request, never from the model.

No partner given means Nimbli, the default partner.
"""
from dataclasses import dataclass, field

from app.core.partner import resolve_partner_id


@dataclass(frozen=True)
class AgentScope:
    partner_id: int | None
    user_id: str
    survey_id: int | None
    conversation_id: str | None = None
    extras: dict = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, "partner_id", resolve_partner_id(self.partner_id))
