"""Persistent source state, provenance and file cleanup ownership."""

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
)
from sqlalchemy import (
    text as sql_text,
)
from sqlalchemy.orm import Mapped, mapped_column

from atlas_api.database import Base
from atlas_api.models import Timestamps, now


class Source(Timestamps, Base):
    __tablename__ = "sources"
    __table_args__ = (
        CheckConstraint("kind IN ('pdf', 'url')", name="ck_source_kind"),
        CheckConstraint(
            "status IN ('queued', 'processing', 'ready', 'failed')", name="ck_source_status"
        ),
        CheckConstraint(
            "(kind = 'pdf' AND storage_key IS NOT NULL AND original_filename IS NOT NULL "
            "AND original_url IS NULL) OR (kind = 'url' AND original_url IS NOT NULL "
            "AND storage_key IS NULL AND original_filename IS NULL)",
            name="ck_source_origin",
        ),
        Index("ix_sources_work_due", "status", "available_at"),
        Index("ix_sources_library", "workspace_id", "created_at", "id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(3))
    title: Mapped[str] = mapped_column(String(240))
    original_filename: Mapped[str | None] = mapped_column(String(240))
    original_url: Mapped[str | None] = mapped_column(String(2048))
    final_url: Mapped[str | None] = mapped_column(String(2048))
    content_type: Mapped[str | None] = mapped_column(String(80))
    checksum: Mapped[str | None] = mapped_column(String(64))
    storage_key: Mapped[UUID | None] = mapped_column(unique=True)
    status: Mapped[str] = mapped_column(String(10), default="queued")
    attempts: Mapped[int] = mapped_column(default=0)
    generation: Mapped[int] = mapped_column(default=1)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(48))
    error_message: Mapped[str | None] = mapped_column(String(240))
    page_count: Mapped[int | None]
    character_count: Mapped[int] = mapped_column(default=0)
    chunk_count: Mapped[int] = mapped_column(default=0)


class SourceChunk(Base):
    __tablename__ = "source_chunks"
    __table_args__ = (
        UniqueConstraint("source_id", "ordinal", name="uq_source_chunk_ordinal"),
        CheckConstraint("ordinal >= 0 AND start_offset < end_offset", name="ck_chunk_position"),
        CheckConstraint("page_number IS NULL OR page_number >= 1", name="ck_chunk_page"),
        Index("ix_source_chunks_search", sql_text(
            "to_tsvector('english'::regconfig, text)"
        ), postgresql_using="gin"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    source_id: Mapped[UUID] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))
    ordinal: Mapped[int]
    text: Mapped[str] = mapped_column(Text)
    start_offset: Mapped[int]
    end_offset: Mapped[int]
    page_number: Mapped[int | None]


class SourceCleanup(Base):
    """A durable deletion receipt, written by the database even on workspace cascade."""

    __tablename__ = "source_cleanup"
    source_id: Mapped[UUID] = mapped_column(primary_key=True)
    storage_key: Mapped[UUID | None]
    generation: Mapped[int]
