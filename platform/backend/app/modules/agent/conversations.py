"""Conversations: stored messages, the window sent to the model, a running summary."""
import json

from sqlalchemy.orm import Session

from app.llm.client import LlmClient, LlmUnavailable
from app.models import AgentConversation, AgentMessage
from app.modules.agent.scope import AgentScope

FOLD_AFTER = 24  # messages not yet in the summary before the oldest are folded in
KEEP = 12        # the newest messages stay out of the summary (they are in the window)


class ConversationNotFound(Exception):
    pass


def get_or_create(db: Session, scope: AgentScope) -> AgentConversation:
    if scope.conversation_id:
        convo = db.get(AgentConversation, scope.conversation_id)
        if (convo is None or convo.partner_id != scope.partner_id
                or convo.user_id != scope.user_id or convo.survey_id != scope.survey_id):
            raise ConversationNotFound(f"Conversation '{scope.conversation_id}' not found.")
        return convo
    convo = AgentConversation(partner_id=scope.partner_id, user_id=scope.user_id,
                              survey_id=scope.survey_id)
    db.add(convo); db.commit(); db.refresh(convo)
    return convo


def append(db: Session, conversation: AgentConversation, role: str, content: str, *,
           tool_name: str | None = None, tool_call_id: str | None = None,
           tool_calls: list | None = None) -> AgentMessage:
    message = AgentMessage(conversation_id=conversation.id, role=role, content=content or "",
                           tool_name=tool_name, tool_call_id=tool_call_id, tool_calls=tool_calls)
    db.add(message)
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


def history(db: Session, conversation: AgentConversation, last_n: int = KEEP) -> list[dict]:
    window = _messages(db, conversation)[-last_n:]
    # A tool result whose request was cut off would be rejected by the model.
    while window and window[0].role == "tool":
        window = window[1:]
    out = [_openai(m) for m in window]
    if conversation.summary:
        out.insert(0, {"role": "system",
                       "content": f"Earlier in this conversation: {conversation.summary}"})
    return out


def maybe_summarise(db: Session, conversation: AgentConversation, client: LlmClient) -> None:
    messages = _messages(db, conversation)
    uncovered = messages[conversation.summarised_count or 0:]
    if len(uncovered) <= FOLD_AFTER:
        return
    fold = uncovered[:-KEEP]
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
    if reply.content.strip():
        conversation.summary = reply.content.strip()
        conversation.summarised_count = (conversation.summarised_count or 0) + len(fold)
        db.commit()
