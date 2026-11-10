"""Redact answers when any supplied evidence is deleted, including uncited passages."""

from alembic import op

revision = "0007_chat_context_redaction"
down_revision = "0006_chat_cascade_redaction"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_chat_retrieval_metadata",
        "chat_turns",
        ["retrieval_metadata"],
        postgresql_using="gin",
        postgresql_ops={"retrieval_metadata": "jsonb_path_ops"},
    )
    op.execute("""
        CREATE OR REPLACE FUNCTION redact_deleted_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE chat_turns SET answer = NULL, status = 'failed', outcome = 'evidence_removed'
            WHERE (id IN (SELECT turn_id FROM chat_citations WHERE chunk_id = OLD.id)
                OR retrieval_metadata @> jsonb_build_object(
                    'context_chunks', jsonb_build_array(OLD.id::text)
                ))
            AND conversation_id IN (
                SELECT id FROM conversations WHERE workspace_id IN (SELECT id FROM workspaces)
            );
            RETURN OLD;
        END;
        $$
    """)


def downgrade() -> None:
    op.drop_index("ix_chat_retrieval_metadata", table_name="chat_turns")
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
