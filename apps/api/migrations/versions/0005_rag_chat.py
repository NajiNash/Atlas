"""Add private conversations, fenced chat turns and live citation references."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005_rag_chat"
down_revision = "0004_semantic_search"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("title", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_conversations_private", "conversations", ["user_id", "workspace_id", "updated_at"]
    )
    op.create_table(
        "chat_turns",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.Uuid(),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text()),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("outcome", sa.String(40)),
        sa.Column("model", sa.String(160), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("prompt_version", sa.String(32), nullable=False),
        sa.Column("retrieval_metadata", JSONB(), nullable=False),
        sa.Column("usage", JSONB(), nullable=False),
        sa.Column("citation_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("conversation_id", "request_id", name="uq_chat_request"),
        sa.CheckConstraint(
            "status IN ('generating','complete','failed','cancelled')", name="ck_chat_status"
        ),
    )
    op.create_index(
        "uq_chat_active",
        "chat_turns",
        ["conversation_id"],
        unique=True,
        postgresql_where=sa.text("status = 'generating'"),
    )
    op.create_index("ix_chat_turns_history", "chat_turns", ["conversation_id", "created_at", "id"])
    op.create_table(
        "chat_citations",
        sa.Column(
            "turn_id",
            sa.Uuid(),
            sa.ForeignKey("chat_turns.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("label", sa.String(8), primary_key=True),
        sa.Column(
            "chunk_id",
            sa.Uuid(),
            sa.ForeignKey("source_chunks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("excerpt_chars", sa.Integer(), nullable=False),
    )
    op.create_index("ix_chat_citations_chunk", "chat_citations", ["chunk_id"])
    op.execute("""
        CREATE FUNCTION redact_deleted_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE chat_turns SET answer = NULL, status = 'failed', outcome = 'evidence_removed'
            WHERE id IN (SELECT turn_id FROM chat_citations WHERE chunk_id = OLD.id);
            RETURN OLD;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER chat_evidence_on_delete BEFORE DELETE ON source_chunks
        FOR EACH ROW EXECUTE FUNCTION redact_deleted_evidence()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER chat_evidence_on_delete ON source_chunks")
    op.execute("DROP FUNCTION redact_deleted_evidence()")
    op.drop_table("chat_citations")
    op.drop_table("chat_turns")
    op.drop_table("conversations")
