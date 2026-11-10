"""Fence older writers, including installations that already applied the first 0008.

This revision never deletes answers or attempts to reconstruct erased content.
"""

import sqlalchemy as sa
from alembic import op

revision = "0009_lineage_writer_fence"
down_revision = "0008_history_dependencies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE source_chunks, chat_turns IN SHARE ROW EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM chat_turns WHERE status = 'generating'")):
        raise RuntimeError(
            "M05 upgrade blocked: drain or explicitly resolve generating turns first."
        )
    ambiguous = op.get_bind().scalar(sa.text("""
        SELECT count(*) FROM chat_turns current WHERE current.status = 'complete'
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
        UPDATE chat_turns SET retrieval_metadata = retrieval_metadata ||
            jsonb_build_object('lineage_version', 1) WHERE status = 'complete'
    """)
    op.execute("""
        CREATE OR REPLACE FUNCTION enforce_chat_lineage() RETURNS trigger LANGUAGE plpgsql AS $$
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
        DROP TRIGGER IF EXISTS chat_lineage_writer ON chat_turns;
        CREATE TRIGGER chat_lineage_writer BEFORE INSERT OR UPDATE ON chat_turns
        FOR EACH ROW EXECUTE FUNCTION enforce_chat_lineage();
    """)


def downgrade() -> None:
    # The corrected 0008 requires this same fence. Never reopen older publishers.
    pass
