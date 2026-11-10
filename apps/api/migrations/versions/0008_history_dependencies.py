"""Conservatively backfill source dependencies for pre-tracking conversation history.

Old turns did not retain history IDs. Include all earlier context in the same
conversation rather than guessing which three answers were visible at generation.
"""

from alembic import op

revision = "0008_history_dependencies"
down_revision = "0007_chat_context_redaction"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE OR REPLACE FUNCTION redact_deleted_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE chat_turns SET answer = NULL, status = 'failed', outcome = 'evidence_removed',
                completed_at = COALESCE(completed_at, CURRENT_TIMESTAMP)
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
    op.execute("""
        WITH dependencies AS (
            SELECT current.id, jsonb_agg(DISTINCT chunk.value) AS chunks
            FROM chat_turns current
            JOIN chat_turns previous ON previous.conversation_id = current.conversation_id
                AND (previous.created_at, previous.id) <= (current.created_at, current.id)
            CROSS JOIN LATERAL jsonb_array_elements(
                COALESCE(previous.retrieval_metadata->'context_chunks', '[]'::jsonb)
            ) chunk
            GROUP BY current.id
        )
        UPDATE chat_turns SET retrieval_metadata = retrieval_metadata ||
            jsonb_build_object('context_chunks', dependencies.chunks)
        FROM dependencies WHERE chat_turns.id = dependencies.id;

        UPDATE chat_turns SET answer = NULL, status = 'failed', outcome = 'evidence_removed',
            completed_at = COALESCE(completed_at, CURRENT_TIMESTAMP)
        WHERE status IN ('complete', 'generating') AND EXISTS (
            SELECT 1 FROM jsonb_array_elements_text(
                COALESCE(retrieval_metadata->'context_chunks', '[]'::jsonb)
            ) chunk WHERE NOT EXISTS (SELECT 1 FROM source_chunks WHERE id::text = chunk.value)
        );
    """)


def downgrade() -> None:
    # Dependencies are compatible with 0007. Never restore redacted source content.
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
