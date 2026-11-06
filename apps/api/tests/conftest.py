"""Disposable, per-test PostgreSQL schemas for database integration."""

import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, delete, insert, inspect, select, text

from atlas_api.models import User, Workspace
from atlas_api.source_models import Source, SourceChunk


@pytest.fixture
def engine():
    url = os.environ.get("ATLAS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set ATLAS_TEST_DATABASE_URL to run real PostgreSQL integration tests")
    admin = create_engine(url)
    schema = "atlas_test_" + uuid4().hex
    with admin.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema},public"})
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    config.set_main_option("script_location", str(Path(__file__).parents[1] / "migrations"))
    config.attributes["version_table_schema"] = schema
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0002_auth_workspaces")
            owner_id, workspace_id = uuid4(), uuid4()
            connection.execute(
                insert(User).values(
                    id=owner_id,
                    email="migration@example.com",
                    password_hash="fixture",
                )
            )
            connection.execute(
                insert(Workspace).values(
                    id=workspace_id,
                    owner_id=owner_id,
                    name="Before M03",
                )
            )
            command.upgrade(config, "0003_document_ingestion")
            source_id = uuid4()
            connection.execute(
                insert(Source).values(
                    id=source_id,
                    workspace_id=workspace_id,
                    kind="url",
                    title="M03 passage",
                    original_url="https://example.org/m03",
                    status="ready",
                    chunk_count=1,
                )
            )
            connection.execute(
                insert(SourceChunk).values(
                    source_id=source_id,
                    ordinal=0,
                    text="Preserved text",
                    start_offset=0,
                    end_offset=14,
                )
            )
            command.upgrade(config, "head")
            assert (
                connection.scalar(select(Workspace.name).where(Workspace.id == workspace_id))
                == "Before M03"
            )
            command.check(config)
            command.downgrade(config, "0003_document_ingestion")
            assert "chunk_embeddings" not in inspect(connection).get_table_names(schema=schema)
            assert (
                connection.scalar(
                    select(SourceChunk.text).where(SourceChunk.source_id == source_id)
                )
                == "Preserved text"
            )
            assert connection.scalar(
                text("SELECT extversion FROM pg_extension WHERE extname='vector'")
            )
            command.downgrade(config, "0002_auth_workspaces")
            assert "sources" not in inspect(connection).get_table_names(schema=schema)
            assert (
                connection.scalar(select(User.email).where(User.id == owner_id))
                == "migration@example.com"
            )
            command.upgrade(config, "head")
            connection.execute(delete(User).where(User.id == owner_id))
            assert "users" in inspect(connection).get_table_names(schema=schema)
            command.check(config)
            command.downgrade(config, "0001_foundation")
            assert "users" not in inspect(connection).get_table_names(schema=schema)
            command.upgrade(config, "head")
        yield engine
    finally:
        engine.dispose()
        # Only this fixture's uniquely generated test schema is removed.
        with admin.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()
