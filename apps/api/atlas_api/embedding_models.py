"""Search profiles, source indexing checkpoints, and stored chunk vectors."""

from datetime import datetime
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from atlas_api.database import Base
from atlas_api.models import Timestamps, now


class EmbeddingProfile(Base):
    __tablename__ = "embedding_profiles"
    __table_args__ = (CheckConstraint("dimensions = 384", name="ck_embedding_dimensions"),)

    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    model: Mapped[str] = mapped_column(String(160))
    revision: Mapped[str] = mapped_column(String(64))
    dimensions: Mapped[int]
    normalized: Mapped[bool]
    query_instruction: Mapped[str] = mapped_column(Text)
    max_tokens: Mapped[int]
    document_encoding: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SourceIndex(Timestamps, Base):
    __tablename__ = "source_indexes"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'processing', 'indexed', 'failed')",
            name="ck_source_index_status",
        ),
        CheckConstraint(
            "indexed_chunks >= 0 AND attempts >= 0 AND generation >= 1",
            name="ck_source_index_progress",
        ),
        Index("ix_source_indexes_due", "profile_id", "status", "available_at", "source_id"),
    )

    source_id: Mapped[UUID] = mapped_column(
        ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True
    )
    profile_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("embedding_profiles.fingerprint"), primary_key=True
    )
    status: Mapped[str] = mapped_column(String(10), default="pending")
    indexed_chunks: Mapped[int] = mapped_column(default=0)
    attempts: Mapped[int] = mapped_column(default=0)
    generation: Mapped[int] = mapped_column(default=1)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(48))


class ChunkEmbedding(Timestamps, Base):
    __tablename__ = "chunk_embeddings"

    chunk_id: Mapped[UUID] = mapped_column(
        ForeignKey("source_chunks.id", ondelete="CASCADE"), primary_key=True
    )
    profile_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("embedding_profiles.fingerprint"), primary_key=True
    )
    vector: Mapped[list[float]] = mapped_column(Vector(384))
