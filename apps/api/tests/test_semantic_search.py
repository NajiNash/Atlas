"""Real PostgreSQL/pgvector and Redis/RQ with deterministic stand-in embeddings."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session
from test_auth_workspaces import HEADERS, register
from test_source_ingestion import context, run  # noqa: F401 -- use the live stack fixture

from atlas_api import indexing
from atlas_api.embedding_models import ChunkEmbedding, EmbeddingProfile, SourceIndex
from atlas_api.embedding_profile import ACTIVE_PROFILE, BATCH_SIZE, MAX_ATTEMPTS
from atlas_api.embedding_provider import InferenceUnavailable
from atlas_api.models import Membership, User, now
from atlas_api.source_models import Source, SourceChunk


def unit(axis: int) -> list[float]:
    return [float(index == axis) for index in range(384)]


class Encoder:
    profile = ACTIVE_PROFILE

    def encode_documents(self, texts: list[str]) -> list[list[float]]:
        return [unit(0 if "coastal" in text else 1) for text in texts]

    def encode_query(self, query: str) -> list[float]:
        return unit(0)


class BrokenEncoder(Encoder):
    def encode_documents(self, texts: list[str]) -> list[list[float]]:
        raise InferenceUnavailable

    def encode_query(self, query: str) -> list[float]:
        raise InferenceUnavailable


@pytest.fixture
def search_stack(context, monkeypatch):  # noqa: F811
    client, engine, settings, delivery, workspace = context
    settings.embedding_url = "http://model.test"
    client.app.state.embedding_provider = Encoder()
    # RQ still delivers the real job. Only the model call and fixture DB routing are replaced.
    monkeypatch.setattr(indexing, "get_settings", lambda: settings)
    monkeypatch.setattr(indexing, "make_engine", lambda _: engine)
    monkeypatch.setattr(indexing, "HttpEmbeddingProvider", lambda _: Encoder())
    return client, engine, delivery, UUID(workspace)


def ready_source(engine, workspace, passages, *, kind="pdf") -> UUID:
    with Session(engine) as db, db.begin():
        source = Source(
            id=uuid4(),
            workspace_id=workspace,
            title="Field observations",
            status="ready",
            kind=kind,
            chunk_count=len(passages),
            storage_key=uuid4() if kind == "pdf" else None,
            original_filename="field.pdf" if kind == "pdf" else None,
            original_url="https://example.org/survey" if kind == "url" else None,
            final_url="https://example.org/survey/final" if kind == "url" else None,
        )
        db.add(source)
        db.flush()
        for ordinal, passage in enumerate(passages):
            db.add(
                SourceChunk(
                    source_id=source.id,
                    ordinal=ordinal,
                    text=passage,
                    start_offset=0,
                    end_offset=len(passage),
                    page_number=ordinal + 1 if kind == "pdf" else None,
                )
            )
        return source.id


def index_view(engine, source_id):
    with Session(engine) as db:
        return db.get(SourceIndex, (source_id, indexing.PROFILE_ID))


def query(client, workspace, *, headers=HEADERS, **body):
    return client.post(
        f"/workspaces/{workspace}/search",
        headers=headers,
        json={"query": "how is the shoreline changing?", **body},
    )


def test_backfill_rq_idempotency_and_ranked_provenance(search_stack):
    client, engine, delivery, workspace = search_stack
    pdf = ready_source(engine, workspace, ["forest inventory", "coastal erosion"])
    url = ready_source(engine, workspace, ["inland rainfall"], kind="url")
    before = query(client, workspace).json()
    assert before == {"items": [], "indexed_sources": 0, "incomplete_sources": 2}
    indexing.reconcile(engine, delivery)
    indexing.reconcile(engine, delivery)
    assert len(delivery) == 2
    run(delivery)
    assert index_view(engine, pdf).status == index_view(engine, url).status == "indexed"
    assert indexing.process(engine, Encoder(), pdf, 1) is None
    results = query(client, workspace).json()
    assert results["indexed_sources"] == 2 and results["incomplete_sources"] == 0
    assert len(results["items"]) == 3
    first = results["items"][0]
    assert first["text"] == "coastal erosion" and first["page_number"] == 2
    assert first["ordinal"] == 1 and first["similarity"] == pytest.approx(1)
    assert UUID(first["source_id"]) == pdf
    assert "vector" not in first
    webpage = next(item for item in results["items"] if item["kind"] == "url")
    assert webpage["url"] == "https://example.org/survey/final"
    assert len(query(client, workspace, limit=1).json()["items"]) == 1
    for invalid in ({"limit": 21}, {"limit": "1"}, {"query": " "}, {"query": "x" * 501}):
        assert query(client, workspace, **invalid).status_code == 422


def test_checkpoint_recovery_concurrency_and_atomic_visibility(search_stack):
    client, engine, delivery, workspace = search_stack
    source = ready_source(engine, workspace, ["coastal habitats"] * (BATCH_SIZE + 1))
    indexing.reconcile(engine, delivery)
    assert indexing.process(engine, Encoder(), source, 1) == 2
    assert index_view(engine, source).indexed_chunks == BATCH_SIZE
    assert not query(client, workspace).json()["items"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(lambda _: indexing.claim(engine, source, 2), range(2)))
    (old,) = [claim for claim in claims if claim is not None]
    with Session(engine) as db, db.begin():
        row = db.get(SourceIndex, (source, indexing.PROFILE_ID))
        row.lease_until = now() - timedelta(seconds=1)
    indexing.reconcile(engine, delivery)
    row = index_view(engine, source)
    assert row.status == "pending" and row.error_code == "worker_interrupted"
    assert row.indexed_chunks == BATCH_SIZE and row.generation == 3
    assert indexing.finish(engine, old, [unit(0)]) is None
    with Session(engine) as db, db.begin():
        db.get(SourceIndex, (source, indexing.PROFILE_ID)).available_at = now()
    assert indexing.process(engine, Encoder(), source, 3) is None
    assert index_view(engine, source).status == "indexed"
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(ChunkEmbedding)) == BATCH_SIZE + 1
    assert len(query(client, workspace).json()["items"]) == 5


def test_inference_failures_and_controlled_reindex(search_stack):
    client, engine, delivery, workspace = search_stack
    source = ready_source(engine, workspace, ["coastal habitats"])
    indexing.reconcile(engine, delivery)
    incompatible = Encoder()
    incompatible.profile = replace(ACTIVE_PROFILE, revision="other")
    indexing.process(engine, incompatible, source, 1)
    index = index_view(engine, source)
    assert index.status == "pending" and index.generation == 2
    assert index.available_at > now() and index.error_code == "inference_unavailable"
    for generation in range(2, MAX_ATTEMPTS + 1):
        with Session(engine) as db, db.begin():
            db.get(SourceIndex, (source, indexing.PROFILE_ID)).available_at = now()
        indexing.process(engine, BrokenEncoder(), source, generation)
    path = f"/workspaces/{workspace}/sources/{source}"
    payload = client.get(path).json()
    assert payload["status"] == "ready" and payload["indexing"]["status"] == "failed"
    assert client.post(f"{path}/reindex", json={}, headers=HEADERS).status_code == 202
    index = index_view(engine, source)
    assert index.attempts == index.indexed_chunks == 0 and index.status == "pending"
    indexing.process(engine, Encoder(), source, index.generation)
    assert index_view(engine, source).status == "indexed"
    client.app.state.embedding_provider = BrokenEncoder()
    response = query(client, workspace)
    assert response.status_code == 503 and "model.test" not in response.text


@pytest.mark.parametrize("delete_workspace", [False, True])
def test_deletion_fences_running_job(search_stack, delete_workspace):
    client, engine, delivery, workspace = search_stack
    source = ready_source(engine, workspace, ["coastal shelf"] * (BATCH_SIZE + 1))
    indexing.reconcile(engine, delivery)
    indexing.process(engine, Encoder(), source, 1)
    job = indexing.claim(engine, source, 2)
    assert job is not None
    path = f"/workspaces/{workspace}"
    body = {}
    if delete_workspace:
        body = {"confirmation": "Field notes"}
    else:
        path += f"/sources/{source}"
    assert client.request("DELETE", path, headers=HEADERS, json=body).status_code == 204
    assert indexing.finish(engine, job, [unit(0)]) is None
    assert index_view(engine, source) is None
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(ChunkEmbedding)) == 0
    assert query(client, workspace).status_code == (404 if delete_workspace else 200)


def test_missing_delivery_and_reindex_fence(search_stack, monkeypatch):
    client, engine, delivery, workspace = search_stack
    source = ready_source(engine, workspace, ["coastal shelf"])
    with monkeypatch.context() as unavailable:
        unavailable.setattr(indexing, "enqueue", lambda *_: False)
        indexing.reconcile(engine, delivery)
    assert len(delivery) == 0 and index_view(engine, source).status == "pending"
    indexing.reconcile(engine, delivery)
    stale_job = indexing.claim(engine, source, 1)
    assert stale_job is not None
    path = f"/workspaces/{workspace}/sources/{source}/reindex"
    assert client.post(path, json={}, headers=HEADERS).status_code == 202
    assert indexing.finish(engine, stale_job, [unit(1)]) is None
    indexing.reconcile(engine, delivery)
    run(delivery)
    assert index_view(engine, source).generation == 2
    assert query(client, workspace).json()["items"][0]["similarity"] == pytest.approx(1)


def test_search_requires_session_csrf_and_membership(search_stack):
    owner, engine, delivery, workspace = search_stack
    source = ready_source(engine, workspace, ["coastal shelf"])
    other_workspace = owner.post(
        "/workspaces", json={"name": "Private notes"}, headers=HEADERS
    ).json()["id"]
    ready_source(engine, UUID(other_workspace), ["coastal confidential"])
    indexing.reconcile(engine, delivery)
    run(delivery)
    assert [item["text"] for item in query(owner, workspace).json()["items"]] == ["coastal shelf"]
    assert query(owner, workspace, headers={}).status_code == 403
    with TestClient(owner.app) as member:
        assert query(member, workspace).status_code == 401
        email = f"member-{uuid4().hex}@example.com"
        assert register(member, email).status_code == 201
        assert query(member, workspace).status_code == 404
        with Session(engine) as db, db.begin():
            user_id = db.scalar(select(User.id).where(User.email == email))
            db.add(Membership(workspace_id=workspace, user_id=user_id, role="member"))
        assert [item["text"] for item in query(member, workspace).json()["items"]] == [
            "coastal shelf"
        ]
        assert query(member, other_workspace).status_code == 404
        path = f"/workspaces/{workspace}/sources/{source}/reindex"
        assert member.post(path, headers=HEADERS, json={}).status_code == 403


def test_indexed_vectors_from_an_old_profile_are_invisible(search_stack):
    client, engine, _, workspace = search_stack
    source = ready_source(engine, workspace, ["coastal marsh"])
    old = replace(ACTIVE_PROFILE, revision="old-revision")
    with Session(engine) as db, db.begin():
        db.add(EmbeddingProfile(fingerprint=old.fingerprint, **asdict(old)))
        db.flush()
        chunk_id = db.scalar(select(SourceChunk.id).where(SourceChunk.source_id == source))
        db.add(
            SourceIndex(
                source_id=source,
                profile_id=old.fingerprint,
                status="indexed",
                indexed_chunks=1,
            )
        )
        db.add(ChunkEmbedding(chunk_id=chunk_id, profile_id=old.fingerprint, vector=unit(0)))
    assert query(client, workspace).json() == {
        "items": [],
        "indexed_sources": 0,
        "incomplete_sources": 1,
    }


def test_library_page_and_poll_counter_share_the_same_snapshot(search_stack):
    client, engine, delivery, workspace = search_stack
    source = ready_source(engine, workspace, ["coastal marsh"])
    indexing.reconcile(engine, delivery)
    published = False

    def publish_before_count(_conn, _cursor, statement, _params, _context, _executemany):
        nonlocal published
        if not published and "count(" in statement and "source_indexes" in statement:
            published = True
            indexing.process(engine, Encoder(), source, 1)

    path = f"/workspaces/{workspace}/sources"
    event.listen(engine, "before_cursor_execute", publish_before_count)
    try:
        first = client.get(path).json()
    finally:
        event.remove(engine, "before_cursor_execute", publish_before_count)
    assert published
    assert first["items"][0]["indexing"]["status"] == "pending"
    assert first["indexing_pending"] == 1
    second = client.get(path).json()
    assert second["items"][0]["indexing"]["status"] == "indexed"
    assert second["indexing_pending"] == 0
