"""Mark proven legacy lineage without guessing or redacting historical answers.

Old turns did not retain history IDs. Refuse ambiguous missing evidence instead
of irreversibly erasing answers whose historical inputs cannot be reconstructed.
"""

import sqlalchemy as sa
from alembic import op

revision = "0008_history_dependencies"
down_revision = "0007_chat_context_redaction"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE source_chunks, chat_turns IN SHARE ROW EXCLUSIVE MODE")
    connection = op.get_bind()
    if connection.scalar(sa.text("SELECT count(*) FROM chat_turns WHERE status = 'generating'")):
        raise RuntimeError(
            "M05 upgrade blocked: drain or explicitly resolve generating turns first."
        )
    ambiguous = connection.scalar(sa.text("""
        SELECT count(*)
        FROM chat_turns current
        WHERE current.status = 'complete'
            AND (NOT current.retrieval_metadata ? 'context_chunks'
                OR EXISTS (SELECT 1 FROM jsonb_array_elements_text(
                    current.retrieval_metadata->'context_chunks'
                ) chunk WHERE NOT EXISTS (SELECT 1 FROM source_chunks WHERE id = chunk.value::uuid))
                OR (current.retrieval_metadata->>'lineage_version' IS DISTINCT FROM '1'
                    AND NOT (current.prompt_version = 'atlas-grounded-v8'
                        AND current.retrieval_metadata ? 'direct_context_chunks')
                    AND EXISTS (SELECT 1 FROM chat_turns previous
                        WHERE previous.conversation_id = current.conversation_id
                        AND (previous.created_at, previous.id) < (current.created_at, current.id)
                        AND (previous.status = 'complete'
                            OR previous.outcome = 'evidence_removed'))))
    """))
    if ambiguous:
        raise RuntimeError(
            f"M05 upgrade blocked: {ambiguous} answers have ambiguous legacy history. "
            "No answers were changed. Review a pre-upgrade backup and resolve explicitly."
        )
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
        UPDATE chat_turns SET retrieval_metadata = retrieval_metadata ||
            jsonb_build_object('lineage_version', 1) WHERE status = 'complete';
    """)
    op.execute("""
        CREATE FUNCTION enforce_chat_lineage() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE check_protocol boolean := TG_OP = 'INSERT';
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                check_protocol := OLD.status = 'generating'
                    OR NEW.answer IS DISTINCT FROM OLD.answer;
            END IF;
            IF NEW.status IN ('generating', 'complete') AND check_protocol THEN
                IF NEW.retrieval_metadata->>'lineage_version' IS DISTINCT FROM '1' THEN
                    RAISE EXCEPTION 'Chat writer upgrade required' USING ERRCODE = '23514';
                END IF;
            END IF;
            IF NEW.status IN ('generating', 'complete') AND TG_OP = 'UPDATE' THEN
                IF NOT (
                    COALESCE(NEW.retrieval_metadata->'context_chunks', '[]'::jsonb) @>
                    COALESCE(OLD.retrieval_metadata->'context_chunks', '[]'::jsonb)) THEN
                    RAISE EXCEPTION 'Chat dependencies cannot be discarded' USING ERRCODE = '23514';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER chat_lineage_writer BEFORE INSERT OR UPDATE ON chat_turns
        FOR EACH ROW EXECUTE FUNCTION enforce_chat_lineage();
    """)


def downgrade() -> None:
    # Dependencies are compatible with 0007. Never restore redacted source content.
    op.execute("DROP TRIGGER chat_lineage_writer ON chat_turns")
    op.execute("DROP FUNCTION enforce_chat_lineage()")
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
