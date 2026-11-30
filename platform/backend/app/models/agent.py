"""Agent tables: conversations, their messages, proposed actions, model calls.

An action is a change the agent proposed (add a source, run now...). It does
nothing until a person approves it; `based_on` records the workflow version it
was built from, so approving a stale proposal is refused.
"""
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.partner import default_partner_id
from app.db.base import Base
from app.models.common import new_id, utcnow


class AgentConversation(Base):
    __tablename__ = "agent_conversations"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    partner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True,
                                            default=default_partner_id)
    user_id: Mapped[str] = mapped_column(String(64))
    survey_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    # Running summary of the older turns, so long chats stay short for the model.
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    # How many of the oldest messages the summary already covers.
    summarised_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow,
                                                 onupdate=utcnow)


class AgentMessage(Base):
    __tablename__ = "agent_messages"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(String(16), ForeignKey("agent_conversations.id"),
                                                 index=True)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant | tool
    content: Mapped[str] = mapped_column(Text, default="")
    tool_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tool_call_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tool_calls: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentAction(Base):
    __tablename__ = "agent_actions"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    partner_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True,
                                            default=default_partner_id)
    user_id: Mapped[str] = mapped_column(String(64))
    survey_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    capability: Mapped[str] = mapped_column(String(32))
    action_type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    preview: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Plain description shown on the Approve button.
    summary: Mapped[str] = mapped_column(Text)
    based_on: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|approved|rejected|failed
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LlmCall(Base):
    """One model call: what it was for and what it cost. Never the prompt itself."""
    __tablename__ = "llm_calls"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    purpose: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentDocument(Base):
    """A piece of text the assistant can search: an indicator, a source, a past run.

    On Postgres with the `vector` extension the table also has an `embedding
    vector(384)` column, added by the migration and written with raw SQL; the
    ORM doesn't map it, so SQLite and the keyword search work without it.
    """
    __tablename__ = "agent_documents"

    id: Mapped[str] = mapped_column(String(16), primary_key=True, default=new_id)
    collection: Mapped[str] = mapped_column(String(32))
    doc_key: Mapped[str] = mapped_column(String(255))
    text: Mapped[str] = mapped_column(Text)
    # Named meta in Python: `metadata` is reserved on SQLAlchemy models.
    meta: Mapped[dict] = mapped_column("metadata", JSON, default=dict)
    # NULL = shared by every partner (the indicator and source catalogues).
    partner_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    survey_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow,
                                                 onupdate=utcnow)

    __table_args__ = (
        # NULL partner/survey = shared; coalesced so shared rows are unique too.
        Index("uq_agent_documents_key", collection, doc_key, func.coalesce(partner_id, 0),
              func.coalesce(survey_id, 0), unique=True),
        Index("ix_agent_documents_lookup", "collection", "partner_id", "survey_id"),
    )
