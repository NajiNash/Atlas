from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from atlas_api.config import Settings
from atlas_api.main import create_app


@pytest.fixture
def client():
    with TestClient(create_app(Settings(_env_file=None))) as test_client:
        yield test_client


def test_health_is_independent_of_database(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "atlas-api"}
    assert response.headers["x-request-id"]


def test_readiness_success(client):
    engine = MagicMock()
    client.app.state.engine = engine
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json()["database"] == "connected"
    engine.connect.return_value.__enter__.return_value.execute.assert_called_once()


def test_readiness_failure_redacts_connection_details(client):
    engine = MagicMock()
    engine.connect.side_effect = OperationalError("secret-password", {}, Exception())
    client.app.state.engine = engine
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"
    assert "secret-password" not in response.text


def test_not_found_is_structured(client):
    response = client.get("/missing")
    assert response.status_code == 404
    assert response.json()["error"]["request_id"] == response.headers["x-request-id"]


def test_cors_allows_only_configured_origin(client):
    assert (
        client.get("/health", headers={"Origin": "http://localhost:3000"}).headers[
            "access-control-allow-origin"
        ]
        == "http://localhost:3000"
    )
    assert (
        "access-control-allow-origin"
        not in client.get("/health", headers={"Origin": "https://untrusted.example"}).headers
    )


def test_settings_load_environment(monkeypatch):
    monkeypatch.setenv("ATLAS_ENVIRONMENT", "test")
    monkeypatch.setenv("ATLAS_CORS_ORIGINS", '["https://atlas.example"]')
    settings = Settings(_env_file=None)
    assert settings.environment == "test"
    assert settings.cors_origins == ["https://atlas.example"]


@pytest.mark.parametrize(
    "overrides", [{"database_url": "sqlite:///test.db"}, {"cors_origins": ["*"]}]
)
def test_settings_reject_unsafe_configuration(overrides):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **overrides)
