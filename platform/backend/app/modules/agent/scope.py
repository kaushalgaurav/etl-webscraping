"""Who is asking and about what. Comes from the request, never from the model."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class AgentScope:
    partner_id: int | None
    user_id: str
    survey_id: int | None
    conversation_id: str | None = None
    extras: dict = field(default_factory=dict)
