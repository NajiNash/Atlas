"""Real-model API for the disposable Research Runs browser test."""

import os
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import event, text

from atlas_api.main import create_app

stack_id = UUID(os.environ["ATLAS_RESEARCH_E2E_STACK_ID"])
cluster_name = f"atlas-m07-{stack_id.hex}"
app = create_app()
engine = app.state.engine


@event.listens_for(engine, "connect")
def verify_database(connection, _record) -> None:
    # Verify the server on each new application connection before any API write.
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('cluster_name')")
        identity = cursor.fetchone()
    connection.rollback()
    if identity != (cluster_name,):
        raise RuntimeError("Research acceptance database identity mismatch")


@app.get("/test/research-stack", include_in_schema=False)
def research_stack() -> dict[str, str]:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(503, "Research acceptance database is unavailable.") from None
    return {"stack_id": str(stack_id)}
