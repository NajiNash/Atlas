"""Keep research admission leases independent of workspace deletion."""

import sqlalchemy as sa
from alembic import op

revision = "0012_research_leases"
down_revision = "0011_research_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "research_leases",
        sa.Column("run_id", sa.Uuid(), primary_key=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.execute("""
        INSERT INTO research_leases (run_id, expires_at)
        SELECT id, slot_until FROM research_runs WHERE slot_until > CURRENT_TIMESTAMP
    """)
    op.drop_column("research_runs", "slot_until")


def downgrade() -> None:
    op.add_column("research_runs", sa.Column("slot_until", sa.DateTime(timezone=True)))
    op.execute("""
        UPDATE research_runs SET slot_until = research_leases.expires_at
        FROM research_leases WHERE research_runs.id = research_leases.run_id
    """)
    op.drop_table("research_leases")
