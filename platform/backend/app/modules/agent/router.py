"""Assistant endpoints for the portal's chat panel.

  POST /agent/chat                       One message in, the assistant's reply out. Send a
                                         conversation_id to resume a chat; an unknown one
                                         (or another user's) starts a fresh chat.
  GET  /agent/conversations              The user's previous chats, newest first
  POST /agent/actions/{id}/approve       Apply a proposed change (404 / 409)
  POST /agent/actions/{id}/reject        Drop it
  GET  /agent/conversations/{id}         The conversation's user/assistant messages
  POST /agent/index                      Re-index the shared search collections

The portal passes `user_id` on every call. Partners are not exposed for now: everything is
Nimbli's (the default partner); the tables keep `partner_id` for white-label later.
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.llm.client import LlmUnavailable
from app.models import AgentMessage
from app.modules.agent import actions, capabilities  # noqa: F401 (registers capabilities)
from app.modules.agent import conversations
from app.modules.agent.conversations import ConversationNotFound
from app.modules.agent.loop import AgentReply, handle_message
from app.modules.agent.rag.indexer import index_catalogue
from app.modules.agent.schemas import (ActionOut, ChatRequest, ConversationItem, ConversationOut,
                                       MessageOut)
from app.modules.agent.scope import AgentScope

router = APIRouter(prefix="/agent", tags=["assistant"])

UNAVAILABLE = "The assistant is unavailable right now."
# Every request is Nimbli's for now (white-label comes later). Then the partner
# will come from the caller's login, not from the address.
PARTNER = None  # None = Nimbli, the default partner
UserParam = Query(min_length=1, max_length=64, description="The portal user asking.")


@router.post("/chat", response_model=AgentReply)
def chat(body: ChatRequest, user_id: str = UserParam,
         db: Session = Depends(get_db)):
    scope = AgentScope(partner_id=PARTNER, user_id=user_id, survey_id=body.survey_id,
                       conversation_id=body.conversation_id)
    try:
        return handle_message(db, scope, body.message)
    except LlmUnavailable:
        raise HTTPException(status_code=503, detail=UNAVAILABLE)


def _decide(fn, action_id: str, user_id: str, db: Session):
    # The survey is the one the action was proposed in; the partner check is
    # done by `actions` (another partner's action is a 404).
    action = actions._get_or_none(db, action_id)
    scope = AgentScope(partner_id=PARTNER, user_id=user_id,
                       survey_id=action.survey_id if action else None)
    try:
        return fn(db, action_id, scope)
    except actions.ActionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except (actions.ActionNotPending, actions.StaleAction) as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/actions/{action_id}/approve", response_model=ActionOut)
def approve(action_id: str, user_id: str = UserParam,
            db: Session = Depends(get_db)):
    return _decide(actions.approve, action_id, user_id, db)


@router.post("/actions/{action_id}/reject", response_model=ActionOut)
def reject(action_id: str, user_id: str = UserParam,
           db: Session = Depends(get_db)):
    return _decide(actions.reject, action_id, user_id, db)


@router.get("/conversations", response_model=list[ConversationItem])
def list_conversations(survey_id: int | None = None, limit: int = Query(default=50, ge=1, le=200),
                       user_id: str = UserParam, db: Session = Depends(get_db)):
    """The user's previous chats (only ones with a message), newest activity first.
    survey_id narrows to one survey. Open one with GET /agent/conversations/{id};
    continue it by sending its id to POST /agent/chat. Send the item's own survey_id
    with both: a chat only resumes within its survey (another survey = a fresh chat)."""
    scope = AgentScope(partner_id=PARTNER, user_id=user_id, survey_id=survey_id)
    return conversations.list_for(db, scope, limit=limit)


@router.get("/conversations/{conversation_id}", response_model=ConversationOut)
def get_conversation(conversation_id: str, survey_id: int | None = None,
                     user_id: str = UserParam,
                     db: Session = Depends(get_db)):
    scope = AgentScope(partner_id=PARTNER, user_id=user_id, survey_id=survey_id,
                       conversation_id=conversation_id)
    try:
        convo = conversations.get_owned(db, scope)
    except ConversationNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    # Text the model wrote alongside a tool call never passed the number guard,
    # so only user messages and final answers are shown.
    messages = [m for m in (db.query(AgentMessage)
                            .filter(AgentMessage.conversation_id == convo.id,
                                    AgentMessage.role.in_(("user", "assistant")),
                                    AgentMessage.content != "")
                            .order_by(AgentMessage.created_at, AgentMessage.id).all())
                if not m.tool_calls]
    return ConversationOut(id=convo.id, survey_id=convo.survey_id,
                           messages=[MessageOut.model_validate(m) for m in messages])


@router.post("/index")
def reindex(user_id: str = UserParam, db: Session = Depends(get_db)):
    return {"indexed": index_catalogue(db)}
