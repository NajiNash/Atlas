"""Rehearse M06 migration/rollback/lock refusal on an isolated restored database only."""

import argparse
import json
from time import perf_counter
from uuid import UUID

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError

REHEARSAL_HOST = "atlas-m06-rehearsal-db"
REHEARSAL_DATABASE = "atlas_m06_restore"
REHEARSAL_USER = "atlas"


def rehearsal_engine(cluster_id: UUID):
    # Deliberately independent of the application settings, .env and database URL.
    engine = create_engine(
        URL.create(
            "postgresql+psycopg", username=REHEARSAL_USER, password="atlas_m06_rehearsal",
            host=REHEARSAL_HOST, port=5432, database=REHEARSAL_DATABASE,
        ),
        connect_args={"connect_timeout": 5, "options": "-c search_path=public"},
    )

    @event.listens_for(engine, "connect")
    def verify_server(connection, _record):
        # Check the actual server on every new connection before exposing it to Alembic.
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT current_database(), current_user, current_setting('cluster_name')"
            )
            identity = cursor.fetchone()
        connection.rollback()
        expected = (REHEARSAL_DATABASE, REHEARSAL_USER, f"atlas-m06-rehearsal-{cluster_id.hex}")
        if identity != expected:
            raise SystemExit("Refusing migration rehearsal: database or cluster identity mismatch")

    return engine


def snapshot(engine) -> dict:
    with engine.connect() as connection:
        names = inspect(connection).get_table_names()
        quote = connection.dialect.identifier_preparer.quote
        return {
            name: list(
                connection.execute(
                    text(
                        "SELECT count(*), md5(coalesce(string_agg(to_jsonb(t)::text, "
                        "'' ORDER BY to_jsonb(t)::text),'')) FROM "
                        + quote(name)
                        + " t"
                    )
                ).one()
            )
            for name in names
            if name != "alembic_version"
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cluster-id", type=UUID, required=True)
    engine = rehearsal_engine(parser.parse_args().cluster_id)
    config = Config("alembic.ini")

    def migrate(target):
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, target)

    def downgrade():
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.downgrade(config, "0009_lineage_writer_fence")

    before = snapshot(engine)
    started = perf_counter()
    migrate("head")
    elapsed = perf_counter() - started
    assert snapshot(engine) == before, "Existing records changed during lexical backfill"
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.check(config)
        assert (
            connection.scalar(
                text("SELECT count(*) FROM pg_indexes WHERE indexname = 'ix_source_chunks_search'")
            )
            == 1
        )
        assert (
            connection.scalar(
                text("SELECT count(*) FROM pg_trigger WHERE tgname = 'chat_lineage_writer'")
            )
            == 1
        )
    downgrade()
    assert snapshot(engine) == before, "Rollback changed original records"
    with engine.begin() as writer:
        writer.exec_driver_sql("LOCK TABLE source_chunks IN ROW EXCLUSIVE MODE")
        try:
            migrate("head")
        except DBAPIError as exc:
            assert exc.orig.sqlstate == "55P03"
        else:
            raise AssertionError("Conflicting writer lock did not refuse migration")
    assert snapshot(engine) == before, "Refused upgrade changed records"
    migrate("head")
    assert snapshot(engine) == before
    print(
        json.dumps(
            {
                "preserved_tables": len(before),
                "preserved_rows": sum(value[0] for value in before.values()),
                "upgrade_seconds": round(elapsed, 3),
                "roundtrip": True,
                "lock_refusal_rollback": True,
                "lineage_fence": True,
            }
        )
    )
    engine.dispose()


if __name__ == "__main__":
    main()
