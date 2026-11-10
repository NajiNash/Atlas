"""Avoid redacting turns whose workspace is already being cascade-deleted."""

from alembic import op

revision = "0006_chat_cascade_redaction"
down_revision = "0005_rag_chat"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION redact_deleted_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE chat_turns SET answer = NULL, status = 'failed', outcome = 'evidence_removed'
            WHERE id IN (SELECT turn_id FROM chat_citations WHERE chunk_id = OLD.id)
            AND conversation_id IN (
                SELECT id FROM conversations WHERE workspace_id IN (SELECT id FROM workspaces)
            );
            RETURN OLD;
        END;
        $$
    """)


def downgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION redact_deleted_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE chat_turns SET answer = NULL, status = 'failed', outcome = 'evidence_removed'
            WHERE id IN (SELECT turn_id FROM chat_citations WHERE chunk_id = OLD.id);
            RETURN OLD;
        END;
        $$
    """)
