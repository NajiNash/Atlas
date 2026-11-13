"""Persist private research runs and invalidate reports when evidence changes."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0011_research_runs"
down_revision = "0010_lexical_retrieval"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "research_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("source_ids", JSONB(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("outcome", sa.String(40)),
        sa.Column("plan", JSONB(), nullable=False),
        sa.Column("steps", JSONB(), nullable=False),
        sa.Column("stages", JSONB(), nullable=False),
        sa.Column("report", JSONB()),
        sa.Column("model_identity", JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column("slot_until", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("workspace_id", "user_id", "request_id", name="uq_research_request"),
        sa.CheckConstraint(
            "status IN ('queued','planning','retrieving','synthesizing',"
            "'completed','insufficient_evidence','failed','cancelled')",
            name="ck_research_status",
        ),
    )
    op.create_index(
        "ix_research_history", "research_runs", ["workspace_id", "user_id", "created_at", "id"]
    )
    op.create_index("ix_research_queue", "research_runs", ["status", "created_at", "id"])
    op.create_table(
        "research_evidence",
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("research_runs.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("chunk_id", sa.Uuid(), sa.ForeignKey("source_chunks.id", ondelete="CASCADE"),
                  primary_key=True),
    )
    op.create_index("ix_research_evidence_chunk", "research_evidence", ["chunk_id"])
    op.execute("""
        CREATE FUNCTION atlas_invalidate_research_evidence() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE affected uuid;
        BEGIN
          FOR affected IN SELECT run_id FROM research_evidence
                          WHERE chunk_id = OLD.id ORDER BY run_id
          LOOP
            UPDATE research_runs
              SET status = CASE WHEN status = 'cancelled' THEN status ELSE 'failed' END,
                  outcome = CASE WHEN status = 'cancelled' THEN outcome ELSE 'evidence_removed' END,
                  steps = '[]'::jsonb, report = NULL,
                  finished_at = COALESCE(finished_at, now()),
                  stages = CASE WHEN status = 'cancelled' OR outcome = 'evidence_removed'
                           THEN stages ELSE stages || jsonb_build_array(
                             jsonb_build_object('status', 'failed', 'at', now())) END
              WHERE id = affected;
          END LOOP;
          IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
          RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER atlas_research_evidence_changed
        BEFORE DELETE OR UPDATE OF text, source_id, ordinal, page_number, start_offset, end_offset
        ON source_chunks FOR EACH ROW EXECUTE FUNCTION atlas_invalidate_research_evidence()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER atlas_research_evidence_changed ON source_chunks")
    op.execute("DROP FUNCTION atlas_invalidate_research_evidence()")
    op.drop_table("research_evidence")
    op.drop_table("research_runs")
