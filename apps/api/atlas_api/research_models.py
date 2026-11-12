"""Durable private research runs and their source dependencies."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from atlas_api.database import Base
from atlas_api.models import now

ACTIVE_STAGES = ("planning", "retrieving", "synthesizing")
ACTIVE_STATUSES = ("queued", *ACTIVE_STAGES)


class ResearchRun(Base):
    __tablename__ = "research_runs"
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", "request_id", name="uq_research_request"),
        Index("ix_research_history", "workspace_id", "user_id", "created_at", "id"),
        Index("ix_research_queue", "status", "created_at", "id"),
        CheckConstraint(
            "status IN ('queued','planning','retrieving','synthesizing',"
            "'completed','insufficient_evidence','failed','cancelled')",
            name="ck_research_status",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    request_id: Mapped[UUID]
    question: Mapped[str] = mapped_column(Text)
    source_ids: Mapped[list[str]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(24), default="queued")
    outcome: Mapped[str | None] = mapped_column(String(40))
    plan: Mapped[list] = mapped_column(JSONB, default=list)
    steps: Mapped[list] = mapped_column(JSONB, default=list)
    stages: Mapped[list] = mapped_column(JSONB, default=list)
    report: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    model_identity: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ResearchLease(Base):
    __tablename__ = "research_leases"

    # The worker owns this lease even if the run is deleted with its workspace.
    run_id: Mapped[UUID] = mapped_column(primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ResearchEvidence(Base):
    __tablename__ = "research_evidence"
    __table_args__ = (Index("ix_research_evidence_chunk", "chunk_id"),)

    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("research_runs.id", ondelete="CASCADE"), primary_key=True
    )
    chunk_id: Mapped[UUID] = mapped_column(
        ForeignKey("source_chunks.id", ondelete="CASCADE"), primary_key=True
    )
