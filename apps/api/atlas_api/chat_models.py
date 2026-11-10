"""Private workspace conversations and generation leases."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from atlas_api.database import Base
from atlas_api.models import Timestamps, now


class Conversation(Timestamps, Base):
    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conversations_private", "user_id", "workspace_id", "updated_at"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(100), default="New inquiry")


class ChatTurn(Base):
    __tablename__ = "chat_turns"
    __table_args__ = (
        UniqueConstraint("conversation_id", "request_id", name="uq_chat_request"),
        CheckConstraint(
            "status IN ('generating','complete','failed','cancelled')", name="ck_chat_status"
        ),
        Index(
            "uq_chat_active",
            "conversation_id",
            unique=True,
            postgresql_where=text("status = 'generating'"),
        ),
        Index("ix_chat_turns_history", "conversation_id", "created_at", "id"),
        Index(
            "ix_chat_retrieval_metadata",
            "retrieval_metadata",
            postgresql_using="gin",
            postgresql_ops={"retrieval_metadata": "jsonb_path_ops"},
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    request_id: Mapped[UUID]
    question: Mapped[str] = mapped_column(Text)
    answer: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), default="generating")
    outcome: Mapped[str | None] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(160))
    provider: Mapped[str] = mapped_column(String(20))
    prompt_version: Mapped[str] = mapped_column(String(32))
    retrieval_metadata: Mapped[dict] = mapped_column(JSONB, default=dict)
    usage: Mapped[dict] = mapped_column(JSONB, default=dict)
    citation_count: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    lease_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ChatCitation(Base):
    __tablename__ = "chat_citations"
    __table_args__ = (Index("ix_chat_citations_chunk", "chunk_id"),)
    turn_id: Mapped[UUID] = mapped_column(
        ForeignKey("chat_turns.id", ondelete="CASCADE"), primary_key=True
    )
    label: Mapped[str] = mapped_column(String(8), primary_key=True)
    chunk_id: Mapped[UUID] = mapped_column(ForeignKey("source_chunks.id", ondelete="CASCADE"))
    excerpt_chars: Mapped[int]
