import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine

from scripts import verify_retrieval_upgrade as rehearsal


@pytest.mark.parametrize("url", [
    "postgresql+psycopg://atlas@db/atlas?application_name=/atlas_m06_restore",
    "postgresql+psycopg://atlas:p%40ss@db/%61tlas_m06_restore",
    "postgresql+psycopg://atlas@db/atlas_m06_restore?dbname=atlas",
])
def test_application_url_cannot_change_rehearsal_target(monkeypatch, url):
    monkeypatch.setenv("ATLAS_DATABASE_URL", url)
    engine = rehearsal.rehearsal_engine(uuid4())
    assert engine.url.host == "atlas-m06-rehearsal-db"
    assert engine.url.database == "atlas_m06_restore"
    assert not engine.url.query
    engine.dispose()


def test_rehearsal_rejects_wrong_cluster_even_when_database_name_matches(monkeypatch):
    url = os.getenv("ATLAS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires disposable PostgreSQL")
    # Simulate host redirection to the CI database and a misleading matching name.
    target = create_engine(url)
    try:
        with target.connect() as connection:
            database, role = connection.exec_driver_sql(
                "SELECT current_database(), current_user"
            ).one()
        monkeypatch.setattr(rehearsal, "REHEARSAL_DATABASE", database)
        monkeypatch.setattr(rehearsal, "REHEARSAL_USER", role)
        monkeypatch.setattr(rehearsal, "create_engine", lambda *_args, **_kwargs: target)
        engine = rehearsal.rehearsal_engine(uuid4())
        # Force a new physical connection so the guard is exercised at checkout.
        engine.dispose()
        with pytest.raises(SystemExit, match="database or cluster identity mismatch"):
            engine.connect()
    finally:
        target.dispose()
