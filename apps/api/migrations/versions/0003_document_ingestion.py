"""Add persistent sources, extracted chunks and durable cleanup receipts."""

import sqlalchemy as sa
from alembic import op

revision = "0003_document_ingestion"
down_revision = "0002_auth_workspaces"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sources",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(3), nullable=False),
        sa.Column("title", sa.String(240), nullable=False),
        sa.Column("original_filename", sa.String(240)),
        sa.Column("original_url", sa.String(2048)),
        sa.Column("final_url", sa.String(2048)),
        sa.Column("content_type", sa.String(80)),
        sa.Column("checksum", sa.String(64)),
        sa.Column("storage_key", sa.Uuid(), unique=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("processing_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("error_code", sa.String(48)),
        sa.Column("error_message", sa.String(240)),
        sa.Column("page_count", sa.Integer()),
        sa.Column("character_count", sa.Integer(), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('pdf', 'url')", name="ck_source_kind"),
        sa.CheckConstraint(
            "status IN ('queued', 'processing', 'ready', 'failed')", name="ck_source_status"
        ),
        sa.CheckConstraint(
            "(kind = 'pdf' AND storage_key IS NOT NULL AND original_filename IS NOT NULL "
            "AND original_url IS NULL) OR (kind = 'url' AND original_url IS NOT NULL "
            "AND storage_key IS NULL AND original_filename IS NULL)",
            name="ck_source_origin",
        ),
    )
    op.create_index("ix_sources_library", "sources", ["workspace_id", "created_at", "id"])
    op.create_index("ix_sources_work_due", "sources", ["status", "available_at"])
    op.create_table(
        "source_chunks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "source_id", sa.Uuid(), sa.ForeignKey("sources.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False),
        sa.Column("end_offset", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer()),
        sa.UniqueConstraint("source_id", "ordinal", name="uq_source_chunk_ordinal"),
        sa.CheckConstraint("ordinal >= 0 AND start_offset < end_offset", name="ck_chunk_position"),
        sa.CheckConstraint("page_number IS NULL OR page_number >= 1", name="ck_chunk_page"),
    )
    op.create_table(
        "source_cleanup",
        sa.Column("source_id", sa.Uuid(), primary_key=True),
        sa.Column("storage_key", sa.Uuid()),
        sa.Column("generation", sa.Integer(), nullable=False),
    )
    op.execute("""
        CREATE FUNCTION record_source_cleanup() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            INSERT INTO source_cleanup (source_id, storage_key, generation)
            VALUES (OLD.id, OLD.storage_key, OLD.generation);
            RETURN OLD;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER source_cleanup_on_delete AFTER DELETE ON sources
        FOR EACH ROW EXECUTE FUNCTION record_source_cleanup()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER source_cleanup_on_delete ON sources")
    op.execute("DROP FUNCTION record_source_cleanup()")
    op.drop_table("source_cleanup")
    op.drop_table("source_chunks")
    op.drop_table("sources")
