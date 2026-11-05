"""Real PostgreSQL smoke check; requires a running migrated database."""

from fastapi.testclient import TestClient
from sqlalchemy import inspect

from atlas_api.main import create_app
from atlas_api.models import Base

with TestClient(create_app()) as client:
    response = client.get("/ready")
    assert response.status_code == 200, response.text
    assert response.json()["database"] == "connected"
    tables = set(inspect(client.app.state.engine).get_table_names())
    assert tables == {"alembic_version", *Base.metadata.tables}, "Unexpected application schema"
    print("PostgreSQL ready; Atlas identity, workspace, and source tables are present.")
