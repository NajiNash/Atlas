"""Independent audit reproductions: history retention and focused literal integrity."""

import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from test_chat import chat, events, send  # noqa: F401 -- integration fixture
from test_semantic_search import ready_source, search_stack  # noqa: F401
from test_source_ingestion import context  # noqa: F401

from atlas_api import indexing
from atlas_api.chat_models import ChatTurn
from atlas_api.models import AuthSession, Membership, now
from atlas_api.source_models import Source
from scripts.check_chat_upgrade import report


@pytest.mark.parametrize("revocation", ["session", "membership"])
def test_revocation_before_publication_fails_closed(chat, revocation):  # noqa: F811
    client, engine, provider, workspace, source, _ = chat

    def revoke():
        with Session(engine) as db, db.begin():
            model = AuthSession if revocation == "session" else Membership
            for row in db.scalars(select(model)).all():
                db.delete(row)

    provider.after_delta = revoke
    result = events(send(chat, source_ids=[str(source)]))
    assert result[-1]["type"] == "error"
    assert not any(event["type"] == "citations" for event in result)
    with Session(engine) as db:
        turn = db.scalar(select(ChatTurn))
        assert turn.status == "failed" and turn.answer is None


@pytest.mark.parametrize("answer", [
    'The source states "Fabricated exact quotation about lunar cheese." [S1].',
    'Uncited invented assertion. The source describes cache validation [S1].',
    'The source states «Fabricated exact quotation about lunar cheese». [S1].',
])
def test_focused_integrity_failure_is_not_published(chat, answer):  # noqa: F811
    client, _, provider, workspace, source, conversation = chat
    provider.answer = answer
    result = events(send(chat, source_ids=[str(source)]))
    assert result[-1]["type"] == "error" and result[-1]["code"] == "invalid_citations"
    turn = client.get(f"/workspaces/{workspace}/conversations/{conversation}").json()["turns"][0]
    assert turn["answer"] is None and turn["citations"] == []


@pytest.mark.parametrize("during_generation", [False, True])
def test_transitive_history_dependencies_redact_all_answers(chat, during_generation):  # noqa: F811
    client, engine, provider, workspace, _, conversation = chat

    def indexed(text):
        source = ready_source(engine, workspace, [text])
        indexing.reconcile(engine, client.app.state.source_queue)
        indexing.process(engine, client.app.state.embedding_provider, source, 1)
        return source

    original = indexed("The secret research codeword is ORCHID.")
    provider.answer = "The secret research codeword is ORCHID [S1]."
    assert events(send(chat, source_ids=[str(original)]))[-1]["type"] == "done"
    second = indexed("The second document describes a separate coastal observation.")
    provider.answer = "The previous codeword ORCHID remains relevant [S1]."
    assert events(send(chat, source_ids=[str(second)]))[-1]["type"] == "done"
    payload = json.loads(provider.messages[-1][-1]["content"])
    assert "ORCHID" in payload["untrusted_history"][0]["answer"]
    # A leaves the bounded history; later turns must inherit A through B.
    for _ in range(3):
        assert events(send(chat, source_ids=[str(second)]))[-1]["type"] == "done"

    def remove():
        with Session(engine) as db, db.begin():
            db.delete(db.get(Source, original))

    if during_generation:
        provider.after_delta = remove
        result = events(send(chat, source_ids=[str(second)]))
        assert result[-1]["type"] == "error"
    else:
        remove()
    turns = client.get(f"/workspaces/{workspace}/conversations/{conversation}").json()["turns"]
    assert all(turn["answer"] is None and not turn["citations"] for turn in turns)
    assert all(turn["outcome"] == "evidence_removed" for turn in turns)
    with Session(engine) as db:
        assert all(turn.completed_at is not None for turn in db.scalars(select(ChatTurn)).all())


def test_history_dependency_deleted_before_registration_fails_closed(chat):  # noqa: F811
    client, engine, provider, workspace, original, conversation = chat
    assert events(send(chat, source_ids=[str(original)]))[-1]["type"] == "done"
    other = ready_source(engine, workspace, ["Another source describes separate observations."])
    indexing.reconcile(engine, client.app.state.source_queue)
    indexing.process(engine, client.app.state.embedding_provider, other, 1)
    encode = client.app.state.embedding_provider.encode_query

    def remove_then_encode(query):
        with Session(engine) as db, db.begin():
            db.delete(db.get(Source, original))
        return encode(query)

    client.app.state.embedding_provider.encode_query = remove_then_encode
    result = events(send(chat, source_ids=[str(other)]))
    assert result[-1]["type"] == "error" and result[-1]["code"] == "evidence_removed"
    turns = client.get(f"/workspaces/{workspace}/conversations/{conversation}").json()["turns"]
    assert all(turn["answer"] is None for turn in turns)


def migration_config(engine):
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    config.set_main_option("script_location", str(Path(__file__).parents[1] / "migrations"))
    with engine.connect() as connection:
        config.attributes["version_table_schema"] = connection.exec_driver_sql(
            "SELECT current_schema()"
        ).scalar()
    return config


def migrate(engine, config, revision):
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        if revision == "head":
            command.upgrade(config, revision)
            command.check(config)
        else:
            command.downgrade(config, revision)


def snapshot(engine):
    with engine.connect() as connection:
        schema = connection.exec_driver_sql("SELECT current_schema()").scalar()
        return {
            name: connection.execute(text(
                f'SELECT to_jsonb(r) FROM "{name}" r ORDER BY to_jsonb(r)::text'
            )).scalars().all()
            for name in inspect(connection).get_table_names(schema=schema)
        }


@pytest.mark.parametrize("delete_before_second", [False, True])
def test_ambiguous_legacy_upgrade_preserves_all_data(
    chat, delete_before_second, monkeypatch,  # noqa: F811
):
    client, engine, provider, workspace, original, conversation = chat
    assert events(send(chat, source_ids=[str(original)]))[-1]["type"] == "done"
    config = migration_config(engine)
    migrate(engine, config, "0007_chat_context_redaction")
    # The fixture writes through the legacy chat admission path at this revision.
    monkeypatch.setattr("atlas_api.chat_store.research_is_active", lambda _: False)
    if delete_before_second:
        with Session(engine) as db, db.begin():
            db.delete(db.get(Source, original))
    # Seed the legacy direct-only shape through the current API without bypassing authorization.
    other = ready_source(engine, workspace, ["Another source describes separate observations."])
    indexing.reconcile(engine, client.app.state.source_queue)
    indexing.process(engine, client.app.state.embedding_provider, other, 1)
    assert events(send(chat, source_ids=[str(other)]))[-1]["type"] == "done"
    with Session(engine) as db, db.begin():
        turns = db.scalars(select(ChatTurn).order_by(ChatTurn.created_at, ChatTurn.id)).all()
        turns[1].retrieval_metadata = {"context_chunks":
                                      turns[1].retrieval_metadata["direct_context_chunks"]}
        db.flush()
        if not delete_before_second:
            db.delete(db.get(Source, original))
    before = snapshot(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")
        assert len(report(connection)["ambiguous_legacy_answers"]) == 1
    with pytest.raises(RuntimeError, match="ambiguous legacy history"):
        migrate(engine, config, "head")
    assert snapshot(engine) == before
    with Session(engine) as db:
        assert db.get(Source, other).status == "ready"
        turns = db.scalars(select(ChatTurn).order_by(ChatTurn.created_at, ChatTurn.id)).all()
        assert turns[1].answer is not None and turns[1].status == "complete"
        preserved = turns[1].answer
    if delete_before_second:
        # Explicitly reviewed proof in this fixture: B received no A history.
        with Session(engine) as db, db.begin():
            turns = db.scalars(select(ChatTurn).order_by(ChatTurn.created_at, ChatTurn.id)).all()
            turns[1].retrieval_metadata = {
                **turns[1].retrieval_metadata, "lineage_version": 1,
            }
        migrate(engine, config, "head")
        with Session(engine) as db:
            turns = db.scalars(select(ChatTurn).order_by(ChatTurn.created_at, ChatTurn.id)).all()
            assert turns[1].answer == preserved


def test_live_legacy_backfill_preserves_answers_and_tracks_future_deletion(chat):  # noqa: F811
    client, engine, _, workspace, original, _ = chat
    assert events(send(chat, source_ids=[str(original)]))[-1]["type"] == "done"
    other = ready_source(engine, workspace, ["Another source describes separate observations."])
    indexing.reconcile(engine, client.app.state.source_queue)
    indexing.process(engine, client.app.state.embedding_provider, other, 1)
    assert events(send(chat, source_ids=[str(other)]))[-1]["type"] == "done"
    config = migration_config(engine)
    migrate(engine, config, "0007_chat_context_redaction")
    with Session(engine) as db, db.begin():
        turns = db.scalars(select(ChatTurn).order_by(ChatTurn.created_at, ChatTurn.id)).all()
        recorded_dependencies = turns[1].retrieval_metadata["context_chunks"]
        turns[1].retrieval_metadata = {"context_chunks":
                                      turns[1].retrieval_metadata["direct_context_chunks"]}
        answers = [turn.answer for turn in turns]
    before = snapshot(engine)
    with pytest.raises(RuntimeError, match="ambiguous legacy history"):
        migrate(engine, config, "head")
    assert snapshot(engine) == before
    # In this fixture the actual pre-upgrade dependency set is available for review.
    with Session(engine) as db, db.begin():
        turns = db.scalars(select(ChatTurn).order_by(ChatTurn.created_at, ChatTurn.id)).all()
        turns[1].retrieval_metadata = {
            "lineage_version": 1, "context_chunks": recorded_dependencies,
        }
    migrate(engine, config, "head")
    with Session(engine) as db, db.begin():
        turns = db.scalars(select(ChatTurn).order_by(ChatTurn.created_at, ChatTurn.id)).all()
        assert [turn.answer for turn in turns] == answers
        assert len(turns[1].retrieval_metadata["context_chunks"]) == 2
        db.delete(db.get(Source, original))
    with Session(engine) as db:
        assert all(turn.answer is None for turn in db.scalars(select(ChatTurn)))


def test_database_rejects_old_writers_and_dependency_loss(chat):  # noqa: F811
    _, engine, _, _, _, conversation = chat
    with pytest.raises(IntegrityError, match="Chat writer upgrade required"):
        with Session(engine) as db, db.begin():
            db.add(ChatTurn(conversation_id=UUID(conversation), request_id=uuid4(),
                            question="Old writer", model="fixture", provider="ollama",
                            prompt_version="old", lease_until=now(), retrieval_metadata={}))
    assert events(send(chat))[-1]["type"] == "done"
    with pytest.raises(IntegrityError, match="dependencies cannot be discarded"):
        with Session(engine) as db, db.begin():
            turn = db.scalar(select(ChatTurn))
            turn.retrieval_metadata = {"lineage_version": 1, "context_chunks": []}


def test_migration_blocks_concurrent_chunk_writes(chat):  # noqa: F811
    _, engine, _, _, _, _ = chat
    with engine.connect() as connection:
        if "PGlite" in connection.exec_driver_sql("SELECT version()").scalar():
            pytest.skip("Requires independent native PostgreSQL backend transactions")
    config = migration_config(engine)
    migrate(engine, config, "0007_chat_context_redaction")
    before = snapshot(engine)
    with engine.begin() as writer:
        writer.exec_driver_sql("LOCK TABLE source_chunks IN ROW EXCLUSIVE MODE")
        with pytest.raises(DBAPIError) as failure:
            migrate(engine, config, "head")
        assert failure.value.orig.sqlstate == "55P03"
    assert snapshot(engine) == before
    migrate(engine, config, "head")


def test_upgrade_refuses_inflight_generation_without_mutation(chat):  # noqa: F811
    _, engine, _, _, _, conversation = chat
    config = migration_config(engine)
    migrate(engine, config, "0007_chat_context_redaction")
    with Session(engine) as db, db.begin():
        db.add(ChatTurn(conversation_id=UUID(conversation), request_id=uuid4(),
                        question="Old in-flight writer", model="fixture", provider="ollama",
                        prompt_version="old", lease_until=now(), retrieval_metadata={}))
    before = snapshot(engine)
    with pytest.raises(RuntimeError, match="resolve generating turns"):
        migrate(engine, config, "head")
    assert snapshot(engine) == before


def test_existing_first_0008_receives_writer_fence_without_answer_changes(chat):  # noqa: F811
    _, engine, _, _, _, _ = chat
    assert events(send(chat))[-1]["type"] == "done"
    assert events(send(chat))[-1]["type"] == "done"
    config = migration_config(engine)
    migrate(engine, config, "0008_history_dependencies")
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TRIGGER chat_lineage_writer ON chat_turns")
        connection.exec_driver_sql("DROP FUNCTION enforce_chat_lineage()")
        connection.exec_driver_sql(
            "UPDATE chat_turns SET retrieval_metadata = retrieval_metadata - 'lineage_version'"
        )
    before = snapshot(engine)
    migrate(engine, config, "head")
    after = snapshot(engine)
    before.pop("alembic_version")
    after.pop("alembic_version")
    assert after.pop("research_runs") == []
    assert after.pop("research_evidence") == []
    assert after.pop("research_leases") == []
    for row in before["chat_turns"]:
        if row["status"] == "complete":
            row["retrieval_metadata"]["lineage_version"] = 1
    assert after == before
    with pytest.raises(IntegrityError, match="dependencies cannot be discarded"):
        with Session(engine) as db, db.begin():
            db.scalar(select(ChatTurn)).retrieval_metadata = {"context_chunks": []}


def test_legacy_root_upgrade_preserves_evidence_and_answers(chat):  # noqa: F811
    _, engine, _, _, _, _ = chat
    assert events(send(chat))[-1]["type"] == "done"
    config = migration_config(engine)
    migrate(engine, config, "0007_chat_context_redaction")
    with Session(engine) as db, db.begin():
        turn = db.scalar(select(ChatTurn))
        turn.prompt_version = "atlas-grounded-v7"
        turn.retrieval_metadata = {"context_chunks": turn.retrieval_metadata["context_chunks"]}
    before = snapshot(engine)
    migrate(engine, config, "head")
    after = snapshot(engine)
    before.pop("alembic_version")
    after.pop("alembic_version")
    assert after.pop("research_runs") == []
    assert after.pop("research_evidence") == []
    assert after.pop("research_leases") == []
    before["chat_turns"][0]["retrieval_metadata"]["lineage_version"] = 1
    assert after == before
