"""Conversations: stored messages, the window sent to the model, a running summary.

A chat names its conversation by id to resume it. An id that is unknown, or
belongs to another user, survey or partner, starts a fresh conversation (the
reply carries the new id); someone else's chat is never resumed or revealed.
"""
import json
import logging

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.llm import client as llm_client
from app.llm.client import LlmClient, LlmUnavailable
from app.models import AgentConversation, AgentMessage, utcnow
from app.modules.agent.scope import AgentScope

KEEP_TURNS = 6   # questions (with their answers) sent to the model each turn
FOLD_TURNS = 2   # older questions waiting before they are folded into the summary
TITLE_CHARS = 80

log = logging.getLogger(__name__)


class ConversationNotFound(Exception):
    pass


def find(db: Session, scope: AgentScope) -> AgentConversation | None:
    """The scope's conversation, only if it belongs to the same partner, user and survey."""
    if not scope.conversation_id:
        return None
    convo = db.get(AgentConversation, scope.conversation_id)
    if (convo is None or convo.partner_id != scope.partner_id
            or convo.user_id != scope.user_id or convo.survey_id != scope.survey_id):
        return None
    return convo


def get_owned(db: Session, scope: AgentScope) -> AgentConversation:
    convo = find(db, scope)
    if convo is None:
        raise ConversationNotFound(f"Conversation '{scope.conversation_id}' not found.")
    return convo


def get_or_create(db: Session, scope: AgentScope) -> AgentConversation:
    """Resume the named conversation, or start a fresh one (see the module note)."""
    convo = find(db, scope)
    if convo is not None:
        return convo
    convo = AgentConversation(partner_id=scope.partner_id, user_id=scope.user_id,
                              survey_id=scope.survey_id)
    db.add(convo); db.commit(); db.refresh(convo)
    return convo


def _title(text: str) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= TITLE_CHARS else text[:TITLE_CHARS - 1].rstrip() + "…"


def list_for(db: Session, scope: AgentScope, limit: int = 50) -> list[dict]:
    """The user's chats that have a message, newest activity first; survey_id None = all.
    The title is the chat's first question."""
    q = (db.query(AgentConversation)
         .filter(AgentConversation.partner_id == scope.partner_id,
                 AgentConversation.user_id == scope.user_id,
                 AgentConversation.id.in_(db.query(AgentMessage.conversation_id)
                                          .filter(AgentMessage.role == "user"))))
    if scope.survey_id is not None:
        q = q.filter(AgentConversation.survey_id == scope.survey_id)
    convos = q.order_by(AgentConversation.updated_at.desc()).limit(limit).all()
    first: dict[str, str] = {}
    for cid, content in (db.query(AgentMessage.conversation_id, AgentMessage.content)
                         .filter(AgentMessage.conversation_id.in_([c.id for c in convos]),
                                 AgentMessage.role == "user")
                         .order_by(AgentMessage.created_at, AgentMessage.id)):
        first.setdefault(cid, content)
    return [{"id": c.id, "survey_id": c.survey_id, "title": _title(first.get(c.id, "")),
             "created_at": c.created_at, "updated_at": c.updated_at} for c in convos]


def append(db: Session, conversation: AgentConversation, role: str, content: str, *,
           tool_name: str | None = None, tool_call_id: str | None = None,
           tool_calls: list | None = None) -> AgentMessage:
    message = AgentMessage(conversation_id=conversation.id, role=role, content=content or "",
                           tool_name=tool_name, tool_call_id=tool_call_id, tool_calls=tool_calls)
    db.add(message)
    conversation.updated_at = utcnow()  # the chat list is ordered by last activity
    db.commit()
    return message


def _messages(db: Session, conversation: AgentConversation) -> list[AgentMessage]:
    return (db.query(AgentMessage).filter(AgentMessage.conversation_id == conversation.id)
            .order_by(AgentMessage.created_at, AgentMessage.id).all())


def _openai(message: AgentMessage) -> dict:
    if message.role == "tool":
        return {"role": "tool", "tool_call_id": message.tool_call_id, "content": message.content}
    out = {"role": message.role, "content": message.content}
    if message.tool_calls:
        out["tool_calls"] = message.tool_calls
    return out


def _window_start(messages: list[AgentMessage], turns: int) -> int:
    """Index of the first message of the last `turns` questions (a turn starts at a user
    message). Counted in questions, not messages: one question can need many lookups."""
    starts = [i for i, m in enumerate(messages) if m.role == "user"]
    return starts[-turns] if len(starts) >= turns else 0


def _last_turn_start(messages: list[AgentMessage]) -> int:
    starts = [i for i, m in enumerate(messages) if m.role == "user"]
    return starts[-1] if starts else 0


def history(db: Session, conversation: AgentConversation, turns: int = KEEP_TURNS) -> list[dict]:
    """The last `turns` questions with their answers. The latest question also keeps its
    lookups (tool calls and results), so "and for Bihar?" knows what was looked up;
    older ones keep only the question and the final answer, which keeps the prompt short."""
    messages = _messages(db, conversation)
    start, latest = _window_start(messages, turns), _last_turn_start(messages)
    window = [m for i, m in enumerate(messages[start:], start)
              if i >= latest or not (m.role == "tool" or m.tool_calls)]
    # A tool result whose request was cut off would be rejected by the model.
    while window and window[0].role == "tool":
        window = window[1:]
    out = [_openai(m) for m in window]
    if conversation.summary:
        out.insert(0, {"role": "system",
                       "content": f"Earlier in this conversation: {conversation.summary}"})
    return out


def recent_tool_results(db: Session, conversation: AgentConversation,
                        turns: int = KEEP_TURNS) -> list[str]:
    """Every lookup result of the questions in the window, also those not sent to the
    model again: an earlier answer may be quoted, and its numbers came from these."""
    messages = _messages(db, conversation)
    return [m.content for m in messages[_window_start(messages, turns):] if m.role == "tool"]


def maybe_summarise(db: Session, conversation: AgentConversation, client: LlmClient) -> None:
    """Fold the questions that have left the window into the running summary, once at
    least FOLD_TURNS of them are waiting. Safe to run twice at once: only one wins."""
    messages = _messages(db, conversation)
    done = conversation.summarised_count or 0
    fold = messages[done:_window_start(messages, KEEP_TURNS)]
    if sum(1 for m in fold if m.role == "user") < FOLD_TURNS:
        return
    transcript = "\n".join(f"{m.role}: {m.content}" for m in fold if m.role != "tool" and m.content)
    prompt = [{"role": "system", "content":
               "Summarise this part of a conversation in a few sentences, keeping what the "
               "user asked for and any decisions. Do not add numbers that are not in it."},
              {"role": "user", "content":
               json.dumps({"previous_summary": conversation.summary or ""}) + "\n" + transcript}]
    try:
        reply = client.chat(prompt, reasoning="low", purpose="summarise")
    except LlmUnavailable:
        return
    summary = reply.content.strip()
    if not summary:
        return
    unchanged = (AgentConversation.summarised_count == done if done
                 else or_(AgentConversation.summarised_count == 0,
                          AgentConversation.summarised_count.is_(None)))
    (db.query(AgentConversation)
     .filter(AgentConversation.id == conversation.id, unchanged)
     .update({"summary": summary, "summarised_count": done + len(fold)},
             synchronize_session=False))
    db.commit()
    db.refresh(conversation)


def summarise_later(conversation_id: str) -> None:
    """Run after the reply has been sent, in its own session, so the user never waits
    for it. Never raises."""
    db = SessionLocal()
    try:
        convo = db.get(AgentConversation, conversation_id)
        if convo is not None:
            maybe_summarise(db, convo, llm_client.get_client())
    except Exception:  # noqa: BLE001 — housekeeping must never break anything
        db.rollback()
        log.warning("summarising conversation %s failed", conversation_id, exc_info=True)
    finally:
        db.close()
