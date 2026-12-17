"""Assistant endpoints for the portal's chat panel.

  POST /agent/chat                       One message in, the assistant's reply out. Send a
                                         conversation_id to resume a chat; an unknown one
                                         (or another user's) starts a fresh chat.
  GET  /agent/conversations              The user's previous chats, newest first
  POST /agent/actions/{id}/approve       Apply a proposed change (404 / 409)
  POST /agent/actions/{id}/reject        Drop it
  GET  /agent/conversations/{id}         The conversation's user/assistant messages
  POST /agent/index                      Re-index the shared search collections (hidden:
                                         done by itself at startup)

The person comes from the portal's signed note (spec 2026-12-16 §7.5); `user_id` is read only
while the portal moves to notes. Partners are not exposed for now: everything is
Nimbli's (the default partner); the tables keep `partner_id` for white-label later.
"""
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.core.access import caller_of
from app.core.api_docs import errors
from app.db.session import get_db
from app.llm.client import LlmUnavailable
from app.models import AgentMessage
from app.modules.agent import actions, capabilities  # noqa: F401 (registers capabilities)
from app.modules.agent import conversations, identity, limits
from app.modules.agent.conversations import ConversationNotFound
from app.modules.agent.loop import AgentReply, handle_message
from app.modules.agent.rag.indexer import index_catalogue
from app.modules.agent.schemas import (ActionOut, ChatRequest, ConversationItem, ConversationOut,
                                       MessageOut)
from app.modules.agent.scope import AgentScope

router = APIRouter(prefix="/agent", tags=["assistant"])

UNAVAILABLE = "Nima is unavailable right now."
# Every request is Nimbli's for now (white-label comes later). Then the partner
# will come from the caller's login, not from the address.
PARTNER = None  # None = Nimbli, the default partner
UserParam = Query(default=None, min_length=1, max_length=64,
                  description="Read only while the portal moves to signed notes: the person is "
                              "taken from the note (Authorization header).")


def _person(request: Request, user_id: str | None, db: Session) -> str:
    """Who is asking: the signed note's person; without a note (login check off), `user_id`.
    A note carrying `legacy_user` moves that old name's chats to the note's person, once."""
    caller = caller_of(request)
    if caller is not None:
        # History moves only from the old name the portal signed into the note (legacy_user), never
        # from the address (anyone could put another person's name there); never for system notes
        # or from a number (the old values are names).
        old = caller.legacy_user
        if old and old != caller.sub and caller.role in ("user", "admin") and not old.isdigit():
            identity.adopt(db, old, caller.sub, PARTNER)
        return caller.sub
    if not user_id:
        raise HTTPException(status_code=400, detail="user_id is required.")
    return user_id


@router.post("/chat", response_model=AgentReply, summary="Send one message to Nima",
             responses=errors(e422="Empty or too-long message.",
                              e429="A daily limit is reached: show `detail` as it is; nothing was "
                                   "saved, and asking again works after midnight (IST).",
                              e503="Nima is unavailable right now: show it and let the user retry."))
def chat(body: ChatRequest, background: BackgroundTasks, request: Request,
         user_id: str | None = UserParam, db: Session = Depends(get_db)):
    """One message in, Nima's reply out. A reply takes 2–45 seconds: set the request timeout to
    **at least 60 s**, show "Thinking…", and disable Send until it arrives.

    **Always replace your stored `conversation_id` with the reply's.** "New chat" = send
    `conversation_id: null`. A chat continues only within its own survey.

    On **503** the question is already saved. In an ongoing chat retry with the same
    `conversation_id`; if it was the first message of a new chat there is no id yet, so the
    chat shows in the history with only the question, and a retry starts another chat.
    """
    scope = AgentScope(partner_id=PARTNER, user_id=_person(request, user_id, db),
                       survey_id=body.survey_id, conversation_id=body.conversation_id)
    try:
        limits.check(db, scope)
    except limits.LimitReached as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    try:
        reply = handle_message(db, scope, body.message)
    except LlmUnavailable:
        raise HTTPException(status_code=503, detail=UNAVAILABLE)
    # Folding old questions into the running summary happens after the reply is sent.
    background.add_task(conversations.summarise_later, reply.conversation_id)
    return reply


def _decide(fn, action_id: str, user_id: str | None, request: Request, db: Session):
    # The survey is the one the action was proposed in; the partner check is
    # done by `actions` (another partner's action is a 404).
    person = _person(request, user_id, db)
    action = actions._get_or_none(db, action_id)
    scope = AgentScope(partner_id=PARTNER, user_id=person,
                       survey_id=action.survey_id if action else None)
    try:
        return fn(db, action_id, scope)
    except actions.ActionNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except (actions.ActionNotPending, actions.StaleAction) as exc:
        raise HTTPException(status_code=409, detail=str(exc))


_DECIDE_ERRORS = errors(e404="Unknown action.",
                        e409="Already decided, or out of date (the refresh setup changed since the "
                             "proposal): show `detail`, suggest asking again, keep the buttons disabled.")


@router.post("/actions/{action_id}/approve", response_model=ActionOut, summary="Approve a proposed change",
             responses=_DECIDE_ERRORS)
def approve(action_id: str, request: Request, user_id: str | None = UserParam,
            db: Session = Depends(get_db)):
    """Applies the change in `pending_action`. Disable both buttons while the call runs.
    Only the person it was proposed to, with edit access to its survey (or an admin)."""
    return _decide(actions.approve, action_id, user_id, request, db)


@router.post("/actions/{action_id}/reject", response_model=ActionOut, summary="Reject a proposed change",
             responses=_DECIDE_ERRORS)
def reject(action_id: str, request: Request, user_id: str | None = UserParam,
           db: Session = Depends(get_db)):
    """Drops the proposal; nothing changes."""
    return _decide(actions.reject, action_id, user_id, request, db)


@router.get("/conversations", response_model=list[ConversationItem], summary="Previous chats (history sidebar)")
def list_conversations(request: Request, survey_id: int | None = None,
                       limit: int = Query(default=50, ge=1, le=200),
                       user_id: str | None = UserParam, db: Session = Depends(get_db)):
    """The user's previous chats (only ones with a message), newest activity first.
    survey_id narrows to one survey (omit it to list chats from all surveys). Open one with GET /agent/conversations/{id};
    continue it by sending its id to POST /agent/chat. Send the item's own survey_id
    with both: a chat only resumes within its survey (another survey = a fresh chat)."""
    scope = AgentScope(partner_id=PARTNER, user_id=_person(request, user_id, db), survey_id=survey_id)
    return conversations.list_for(db, scope, limit=limit)


@router.get("/conversations/{conversation_id}", response_model=ConversationOut,
            summary="Messages of one chat",
            responses=errors(e404="The chat is gone or belongs to another user/survey: remove it "
                                  "from the list."))
def get_conversation(conversation_id: str, request: Request,
                     survey_id: int | None = Query(default=None, description="The chat's own survey_id."),
                     user_id: str | None = UserParam,
                     db: Session = Depends(get_db)):
    """User questions and Nima's final answers, oldest first (assistant content is Markdown).
    Then set the current conversation to this id. Old proposed-change cards are not included."""
    scope = AgentScope(partner_id=PARTNER, user_id=_person(request, user_id, db), survey_id=survey_id,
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


@router.post("/index", summary="Re-index the shared search collections", include_in_schema=False)
def reindex(user_id: str | None = UserParam, db: Session = Depends(get_db)):
    """Not needed in normal use: the server fills these lists by itself at startup when
    they are missing or out of date. Kept for a manual re-fill."""
    return {"indexed": index_catalogue(db)}
