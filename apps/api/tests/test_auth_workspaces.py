"""Real PostgreSQL contracts, isolated in a temporary schema; never SQLite."""

import os
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session

from atlas_api.config import Settings
from atlas_api.main import create_app
from atlas_api.models import AuthSession, Membership, User, now
from atlas_api.routes import database
from atlas_api.security import digest

HEADERS = {"Origin": "http://localhost:3000", "X-Atlas-CSRF": "1"}
PASSWORD = "a unique research passphrase"


@pytest.fixture(scope="module")
def engine():
    url = os.environ.get("ATLAS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set ATLAS_TEST_DATABASE_URL to run real PostgreSQL integration tests")
    admin = create_engine(url)
    schema = "atlas_test_" + uuid4().hex
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    config.set_main_option("script_location", str(Path(__file__).parents[1] / "migrations"))
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            assert "users" in inspect(connection).get_table_names()
            command.check(config)
            command.downgrade(config, "0001_foundation")
            assert "users" not in inspect(connection).get_table_names()
            command.upgrade(config, "head")
        yield engine
    finally:
        engine.dispose()
        # Only this fixture's uniquely generated test schema is removed.
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


@pytest.fixture
def context(engine):
    with engine.connect() as connection:
        transaction = connection.begin()
        app = create_app(Settings(_env_file=None, environment="test"))
        app.state.engine.dispose()
        app.state.engine = engine

        def test_database():
            with Session(bind=connection, join_transaction_mode="create_savepoint") as db:
                yield db

        app.dependency_overrides[database] = test_database
        with (
            TestClient(app) as client,
            Session(bind=connection, join_transaction_mode="create_savepoint") as db,
        ):
            yield client, db, app
        transaction.rollback()


def register(client, email="person@example.com"):
    return client.post(
        "/auth/register", headers=HEADERS, json={"email": email, "password": PASSWORD}
    )


def test_registration_cookie_digest_and_duplicate(context):
    client, db, _ = context
    response = register(client, " Person@Example.COM ")
    assert response.status_code == 201
    assert response.json()["email"] == "person@example.com"
    assert set(response.json()) == {"id", "email"}
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Max-Age=604800" in cookie
    token = client.cookies.get("atlas_session")
    stored = db.scalar(select(AuthSession))
    assert stored.token_digest == digest(token) and stored.token_digest != token
    assert db.scalar(select(User)).password_hash.startswith("$argon2id$")
    assert client.get("/auth/me").status_code == 200
    assert register(client).status_code == 409


@pytest.mark.parametrize(
    "body",
    [
        {"email": "bad", "password": PASSWORD},
        {"email": "x@example.com", "password": "weak"},
        {"email": "x@example.com", "password": "a" * 129},
    ],
)
def test_invalid_registration_is_safe(context, body):
    response = context[0].post("/auth/register", headers=HEADERS, json=body)
    assert response.status_code == 422
    assert body["password"] not in response.text
    assert "request_id" in response.json()["error"]


def test_login_logout_rotation_and_revocation(context):
    client, db, _ = context
    register(client)
    original = client.cookies.get("atlas_session")
    assert client.post("/auth/logout", headers=HEADERS, json={}).status_code == 204
    assert client.get("/auth/me").status_code == 401
    client.cookies.set("atlas_session", original, domain="testserver.local", path="/")
    assert client.get("/auth/me").status_code == 401
    login = client.post(
        "/auth/login", headers=HEADERS, json={"email": "PERSON@example.com", "password": PASSWORD}
    )
    assert login.status_code == 200
    assert client.cookies.get("atlas_session") != original
    assert db.scalar(
        select(AuthSession).where(AuthSession.token_digest == digest(original))
    ).revoked_at
    assert client.get("/auth/me").status_code == 200


def test_missing_invalid_and_expired_session(context):
    client, db, _ = context
    assert client.get("/auth/me").status_code == 401
    client.cookies.set("atlas_session", "invalid")
    assert client.get("/workspaces").status_code == 401
    client.cookies.clear()
    register(client)
    session = db.scalar(select(AuthSession))
    session.expires_at = now() - timedelta(seconds=1)
    db.commit()
    assert client.get("/auth/me").status_code == 401
    assert client.post("/workspaces", headers=HEADERS, json={"name": "private"}).status_code == 401


def test_invalid_login_consistency_and_rate_limit(context):
    client, _, _ = context
    register(client)
    responses = [
        client.post("/auth/login", headers=HEADERS, json={"email": email, "password": "wrong"})
        for email in ["person@example.com", "missing@example.com"]
    ]
    assert [r.status_code for r in responses] == [401, 401]
    assert responses[0].json()["error"]["message"] == responses[1].json()["error"]["message"]
    for _ in range(9):
        response = client.post(
            "/auth/login",
            headers=HEADERS,
            json={"email": "person@example.com", "password": "wrong"},
        )
    assert response.status_code == 429
    assert (
        client.post(
            "/auth/login",
            headers=HEADERS,
            json={"email": "person@example.com", "password": PASSWORD},
        ).status_code
        == 429
    )


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "https://evil.example", "X-Atlas-CSRF": "1"},
        {"Origin": "http://localhost:3000"},
        {"Origin": "null", "X-Atlas-CSRF": "1"},
    ],
)
def test_csrf_covers_auth_and_workspaces(context, headers):
    client, _, _ = context
    assert client.post("/auth/login", headers=headers, json={}).status_code == 403
    register(client)
    assert client.post("/workspaces", headers=headers, json={"name": "blocked"}).status_code == 403
    assert client.post("/auth/logout", headers=headers, json={}).status_code == 403


def test_workspace_lifecycle_and_confirmation(context):
    client, _, _ = context
    register(client)
    assert client.get("/workspaces").json() == []
    response = client.post("/workspaces", headers=HEADERS, json={"name": "  Field notes  "})
    assert response.status_code == 201
    item = response.json()
    assert item["name"] == "Field notes" and item["role"] == "owner"
    path = f"/workspaces/{item['id']}"
    assert client.get(path).json() == item
    assert client.get("/workspaces").json() == [item]
    updated = client.patch(path, headers=HEADERS, json={"name": "New name"})
    assert updated.status_code == 200 and updated.json()["name"] == "New name"
    assert (
        client.request("DELETE", path, headers=HEADERS, json={"confirmation": "wrong"}).status_code
        == 409
    )
    assert (
        client.request(
            "DELETE", path, headers=HEADERS, json={"confirmation": "New name"}
        ).status_code
        == 204
    )
    assert client.get(path).status_code == 404
    assert client.get("/workspaces").json() == []


def test_cross_user_isolation_and_member_permissions(context):
    client, db, app = context
    owner = register(client).json()
    item = client.post("/workspaces", headers=HEADERS, json={"name": "Private"}).json()
    path = f"/workspaces/{item['id']}"
    with TestClient(app) as other:
        outsider = register(other, "other@example.com").json()
        assert other.get("/workspaces").json() == []
        assert other.get(path).status_code == 404
        assert other.patch(path, headers=HEADERS, json={"name": "stolen"}).status_code == 404
        assert (
            other.request(
                "DELETE", path, headers=HEADERS, json={"confirmation": "Private"}
            ).status_code
            == 404
        )
        from uuid import UUID

        db.add(
            Membership(workspace_id=UUID(item["id"]), user_id=UUID(outsider["id"]), role="member")
        )
        db.commit()
        assert other.get(path).json()["role"] == "member"
        assert other.get("/workspaces").json()[0]["owner_id"] == owner["id"]
        assert other.patch(path, headers=HEADERS, json={"name": "stolen"}).status_code == 403
        assert (
            other.request(
                "DELETE", path, headers=HEADERS, json={"confirmation": "Private"}
            ).status_code
            == 403
        )
    assert client.get(path).json()["name"] == "Private"


def test_workspace_validation_and_cannot_supply_owner(context):
    client, _, _ = context
    register(client)
    for body in [
        {"name": " "},
        {"name": "a" * 101},
        {"name": "bad\nname"},
        {"name": "x", "owner_id": str(uuid4())},
        {"name": "x", "role": "owner"},
    ]:
        assert client.post("/workspaces", headers=HEADERS, json=body).status_code == 422


def test_production_cookie_and_simple_request_rejected(context):
    client, _, app = context
    settings = Settings(
        _env_file=None,
        environment="production",
        cookie_secure=True,
        cors_origins=["https://atlas.example"],
    )
    production = create_app(settings)
    production.state.engine.dispose()
    production.state.engine = app.state.engine
    production.dependency_overrides[database] = app.dependency_overrides[database]
    with TestClient(production, base_url="https://atlas.example") as secure:
        response = secure.post(
            "/auth/register",
            headers={"Origin": "https://atlas.example", "X-Atlas-CSRF": "1"},
            json={"email": "secure@example.com", "password": PASSWORD},
        )
        assert response.status_code == 201
        cookie = response.headers["set-cookie"]
        assert "__Host-atlas_session=" in cookie and "Secure" in cookie
        assert "HttpOnly" in cookie and "Path=/" in cookie and "Domain=" not in cookie
        assert secure.get("/auth/me").status_code == 200
    response = client.post(
        "/auth/login",
        headers={**HEADERS, "Content-Type": "text/plain"},
        content='{"email":"person@example.com"}',
    )
    assert response.status_code == 403


def test_throttle_window_recovers(context):
    from atlas_api.models import AuthRateLimit

    client, db, _ = context
    for _ in range(11):
        response = client.post(
            "/auth/login",
            headers=HEADERS,
            json={"email": "person@example.com", "password": "wrong"},
        )
    assert response.status_code == 429
    for counter in db.scalars(select(AuthRateLimit)):
        counter.window_start = now() - timedelta(minutes=16)
    db.commit()
    assert register(client).status_code == 201
