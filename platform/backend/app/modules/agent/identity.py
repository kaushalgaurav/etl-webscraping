"""Nima's person comes from the portal's signed note (spec 2026-12-16 §7.5).

Chats, proposals and daily counts used to be stored under the `user_id` the portal put in the
address (user names, not MYSQL-A users.id). While the portal sends both the note and the old
`user_id`, the first verified call moves that name's rows to the note's person, once, so nobody
loses their history. Both values come from Laravel's verified call, so nobody can claim someone
else's chats.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.log import get_logger
from app.core.partner import resolve_partner_id
from app.models import AgentAction, AgentConversation

log = get_logger(__name__)


def adopt(db: Session, old: str, new: str, partner_id: int | None) -> int:
    """Move `old`'s conversations and proposals to `new` (one partner); returns rows moved."""
    if not old or not new or old == new:
        return 0
    partner = resolve_partner_id(partner_id)
    moved = 0
    for model in (AgentConversation, AgentAction):
        moved += (db.query(model)
                  .filter(model.user_id == old, model.partner_id == partner)
                  .update({model.user_id: new}, synchronize_session=False))
    db.commit()
    if moved:
        log.info("nima user adopted old=%s new=%s rows=%d", old, new, moved)
    return moved
