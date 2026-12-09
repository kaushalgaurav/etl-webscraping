"""Pending actions: changes the agent proposed, applied only when a person approves.

Approval is claimed with a conditional UPDATE (pending → applying), so
pressing Approve twice, or from two tabs, runs the handler once. A restart while
a change is being applied leaves it "applying"; startup marks those failed
(`reap_interrupted`), so the card never stays stuck.
"""
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models import AgentAction, utcnow
from app.modules.agent import registry
from app.modules.agent.capability import ToolError
from app.modules.agent.scope import AgentScope


class ActionNotFound(Exception):
    pass


class ActionNotPending(Exception):
    pass


class StaleAction(Exception):
    """What the action was built on has changed since it was proposed."""


def create_pending(db: Session, scope: AgentScope, *, capability: str, action_type: str,
                   payload: dict, summary: str, preview: dict | None = None,
                   based_on: dict | None = None) -> AgentAction:
    action = AgentAction(partner_id=scope.partner_id, user_id=scope.user_id,
                         survey_id=scope.survey_id, conversation_id=scope.conversation_id,
                         capability=capability, action_type=action_type, payload=payload,
                         preview=preview, summary=summary, based_on=based_on)
    db.add(action); db.commit(); db.refresh(action)
    return action


def _get_or_none(db: Session, action_id: str) -> AgentAction | None:
    return db.get(AgentAction, action_id)


def _get(db: Session, action_id: str, scope: AgentScope) -> AgentAction:
    action = db.get(AgentAction, action_id)
    if action is None or action.partner_id != scope.partner_id:
        raise ActionNotFound(f"Action '{action_id}' not found.")
    return action


def _claim(db: Session, action: AgentAction, to: str) -> None:
    claimed = db.execute(update(AgentAction)
                         .where(AgentAction.id == action.id, AgentAction.status == "pending")
                         .values(status=to)
                         .execution_options(synchronize_session=False)).rowcount
    db.commit()
    db.refresh(action)
    if not claimed:
        raise ActionNotPending(f"This action is already {action.status}.")


def _decide(db: Session, action: AgentAction, scope: AgentScope, status: str, **fields) -> None:
    action.status = status
    action.decided_by = scope.user_id
    action.decided_at = utcnow()
    for name, value in fields.items():
        setattr(action, name, value)
    db.commit()
    db.refresh(action)


def approve(db: Session, action_id: str, scope: AgentScope) -> AgentAction:
    action = _get(db, action_id, scope)
    _claim(db, action, "applying")
    try:
        handler = registry.get(action.capability).action_handlers[action.action_type]
        result = handler(db, scope, action)
    except StaleAction as exc:
        db.rollback()
        _decide(db, action, scope, "failed", error=str(exc))
        raise
    except (ToolError, KeyError) as exc:
        db.rollback()
        message = str(exc) if isinstance(exc, ToolError) else f"No handler for {exc}."
        _decide(db, action, scope, "failed", error=message)
        return action
    except Exception as exc:  # noqa: BLE001 — never leave an action stuck in "applying"
        db.rollback()
        _decide(db, action, scope, "failed", error=f"Could not apply: {exc}")
        return action
    _decide(db, action, scope, "approved", result=result)
    return action


INTERRUPTED = ("The server restarted while this change was being applied, so it may be only "
               "partly done. Check the Auto refresh screen, then ask Nima again if needed.")


def reap_interrupted(db: Session) -> int:
    """Mark changes cut off by a restart as failed; returns how many."""
    count = (db.query(AgentAction).filter(AgentAction.status == "applying")
             .update({"status": "failed", "error": INTERRUPTED, "decided_at": utcnow()},
                     synchronize_session=False))
    db.commit()
    return count


def reject(db: Session, action_id: str, scope: AgentScope) -> AgentAction:
    action = _get(db, action_id, scope)
    _claim(db, action, "rejected")
    _decide(db, action, scope, "rejected")
    return action
