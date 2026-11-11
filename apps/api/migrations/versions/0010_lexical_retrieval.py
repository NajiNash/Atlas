"""Index unchanged source text for transactional PostgreSQL full-text retrieval."""

import sqlalchemy as sa
from alembic import op

revision = "0010_lexical_retrieval"
down_revision = "0009_lineage_writer_fence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Fail atomically rather than waiting indefinitely behind ingestion/writers.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '60s'")
    op.create_index(
        "ix_source_chunks_search",
        "source_chunks",
        [sa.text("to_tsvector('english'::regconfig, text)")],
        postgresql_using="gin",
    )


def downgrade() -> None:
    op.drop_index("ix_source_chunks_search", table_name="source_chunks")
