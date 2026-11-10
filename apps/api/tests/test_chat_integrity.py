"""Independent audit reproductions: history retention and focused literal integrity."""

import json
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_chat import chat, events, send  # noqa: F401 -- integration fixture
from test_semantic_search import ready_source, search_stack  # noqa: F401
from test_source_ingestion import context  # noqa: F401

from atlas_api import indexing
from atlas_api.chat_models import ChatTurn
from atlas_api.models import AuthSession, Membership
from atlas_api.source_models import Source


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


def test_legacy_history_backfill_redacts_existing_descendants(chat):  # noqa: F811
    client, engine, provider, workspace, original, conversation = chat
    assert events(send(chat, source_ids=[str(original)]))[-1]["type"] == "done"
    other = ready_source(engine, workspace, ["Another source describes separate observations."])
    indexing.reconcile(engine, client.app.state.source_queue)
    indexing.process(engine, client.app.state.embedding_provider, other, 1)
    assert events(send(chat, source_ids=[str(other)]))[-1]["type"] == "done"
    config = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    config.set_main_option("script_location", str(Path(__file__).parents[1] / "migrations"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        config.attributes["version_table_schema"] = connection.exec_driver_sql(
            "SELECT current_schema()"
        ).scalar()
        command.downgrade(config, "0007_chat_context_redaction")
    with Session(engine) as db, db.begin():
        turns = db.scalars(select(ChatTurn).order_by(ChatTurn.created_at, ChatTurn.id)).all()
        # Reproduce 0007's direct-only metadata, then delete A before upgrading.
        turns[1].retrieval_metadata = {"context_chunks":
                                      turns[1].retrieval_metadata["direct_context_chunks"]}
        db.flush()
        db.delete(db.get(Source, original))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        command.check(config)
    with Session(engine) as db:
        assert db.get(Source, other).status == "ready"
        assert all(turn.answer is None and turn.outcome == "evidence_removed"
                   for turn in db.scalars(select(ChatTurn)).all())
