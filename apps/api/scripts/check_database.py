"""Real PostgreSQL smoke check; requires a running migrated database."""

from fastapi.testclient import TestClient
from sqlalchemy import inspect

from atlas_api.main import create_app

with TestClient(create_app()) as client:
    response = client.get("/ready")
    assert response.status_code == 200, response.text
    assert response.json()["database"] == "connected"
    assert inspect(client.app.state.engine).get_table_names() == ["alembic_version"]
    print("PostgreSQL ready; only the Alembic version table exists.")
