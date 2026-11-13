"""Integration tests against isolated PostgreSQL schemas and Redis queues."""

import os
import signal
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from time import monotonic, sleep, time
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from fixture_worker import FIXTURE_URL, controlled_fetch
from pdf_fixture import pdf_bytes
from rq import Queue, SimpleWorker
from rq.job import Job
from rq.serializers import JSONSerializer
from rq.timeouts import TimerDeathPenalty
from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session
from test_auth_workspaces import HEADERS, register

from atlas_api import ingestion_jobs, ingestion_recovery
from atlas_api.config import Settings
from atlas_api.ingestion_errors import IngestionError
from atlas_api.ingestion_jobs import claim, process, publish
from atlas_api.ingestion_queue import job_id, queue
from atlas_api.ingestion_recovery import reconcile, sweep_orphans
from atlas_api.main import create_app
from atlas_api.models import AuthSession, Membership, now
from atlas_api.source_extract import Extracted
from atlas_api.source_models import Source, SourceChunk, SourceCleanup
from atlas_api.source_storage import original_path
from atlas_api.source_text import Segment, chunk_text


class TestWorker(SimpleWorker):
    __test__ = False
    death_penalty_class = TimerDeathPenalty


@pytest.fixture
def context(engine, tmp_path, monkeypatch):
    redis_url = os.environ.get("ATLAS_TEST_REDIS_URL")
    if not redis_url:
        pytest.skip("Set ATLAS_TEST_REDIS_URL to exercise real Redis/RQ")
    settings = Settings(
        _env_file=None,
        environment="test",
        redis_url=redis_url,
        source_storage=tmp_path,
        job_timeout_seconds=5,
        max_source_attempts=2,
    )
    connection = queue(settings).connection
    connection.ping()
    delivery = Queue(f"atlas-test-{uuid4().hex}", connection=connection, serializer=JSONSerializer)
    app = create_app(settings)
    app.state.engine.dispose()
    app.state.source_queue.connection.close()
    app.state.engine = engine
    app.state.source_queue = delivery
    monkeypatch.setattr(ingestion_jobs, "get_settings", lambda: settings)
    monkeypatch.setattr(ingestion_jobs, "make_engine", lambda _: engine)
    with TestClient(app) as client:
        response = register(client, f"ingestion-{uuid4().hex}@example.com")
        assert response.status_code == 201
        workspace = client.post("/workspaces", json={"name": "Field notes"}, headers=HEADERS)
        assert workspace.status_code == 201
        yield client, engine, settings, delivery, workspace.json()["id"]
        delivery.empty()


def upload(client, workspace_id, payload, filename="field.pdf", headers=HEADERS):
    return client.post(
        f"/workspaces/{workspace_id}/sources/upload",
        headers=headers,
        files={"file": (filename, payload, "application/pdf")},
    )


def run(delivery):
    TestWorker([delivery], connection=delivery.connection, serializer=JSONSerializer).work(
        burst=True, logging_level="WARNING"
    )


def source_url(workspace_id, source_id=""):
    return f"/workspaces/{workspace_id}/sources" + (f"/{source_id}" if source_id else "")


def test_upload_real_rq_and_paginated_pdf_provenance(context):
    client, engine, settings, delivery, workspace = context
    created = upload(
        client, workspace, pdf_bytes("First field note", "Second field note"), "../../field.pdf"
    )
    assert created.status_code == 202, created.text
    item = created.json()
    assert item["status"] == "queued" and item["original_filename"] == "field.pdf"
    assert "storage_key" not in item and "lease_until" not in item
    uid = UUID(item["id"])
    assert original_path(settings.source_storage, uid).is_file()
    run(delivery)
    path = source_url(workspace, uid)
    ready = client.get(path).json()
    assert ready["status"] == "ready" and ready["page_count"] == ready["chunk_count"] == 2
    first = client.get(f"{path}/chunks?limit=1").json()
    second = client.get(f"{path}/chunks?limit=1&offset={first['next_offset']}").json()
    assert first["items"][0]["page_number"] == 1
    assert second["items"][0]["page_number"] == 2
    assert second["items"][0]["text"] == "Second field note"
    process(engine, settings, uid, 1)
    assert client.get(path).json()["attempts"] == 1
    assert len(client.get(f"{path}/chunks").json()["items"]) == 2
    assert upload(client, workspace, pdf_bytes("Second PDF"), "second.pdf").status_code == 202
    page = client.get(source_url(workspace) + "?limit=1").json()
    assert page["items"][0]["title"] == "second.pdf" and page["next_offset"] == 1
    assert client.get(source_url(workspace) + "?limit=51").status_code == 422


def test_url_job_preserves_original_final_and_title(context, monkeypatch):
    client, _, _, delivery, workspace = context
    monkeypatch.setattr(ingestion_jobs, "fetch_html", controlled_fetch)
    result = client.post(source_url(workspace) + "/url", headers=HEADERS, json={"url": FIXTURE_URL})
    assert result.status_code == 202 and result.json()["status"] == "queued"
    run(delivery)
    path = source_url(workspace, result.json()["id"])
    item = client.get(path).json()
    assert item["status"] == "ready"
    assert item["title"] == "Atlas Coastal Survey"
    assert item["original_url"] == FIXTURE_URL and item["final_url"] == FIXTURE_URL + "/final"
    assert "northern shoreline" in client.get(path + "/chunks").json()["items"][0]["text"]


def test_multipart_csrf_limits_and_session_expiration(context):
    client, engine, settings, _, workspace = context
    path = source_url(workspace)
    payload = pdf_bytes("Secure document")
    assert upload(client, workspace, payload, headers={}).status_code == 403
    assert (
        upload(
            client,
            workspace,
            payload,
            headers={
                **HEADERS,
                "Origin": "https://example.net",
            },
        ).status_code
        == 403
    )
    assert client.post(path + "/upload", headers=HEADERS, json={}).status_code == 403
    assert (
        client.post(path + "/url", headers=HEADERS, files={"file": ("bad", payload)}).status_code
        == 403
    )
    assert (
        client.post(path + "/url", headers=HEADERS, json={"url": "http://127.0.0.1"}).status_code
        == 422
    )
    assert upload(client, workspace, b"not pdf").status_code == 415
    assert upload(client, workspace, b"").status_code == 415
    settings.pdf_max_bytes = 1024
    assert upload(client, workspace, b"%PDF-1.7" + b"a" * 1024).status_code == 413
    assert upload(client, workspace, b"%PDF-1.7" + b"a" * 70000).status_code == 413
    streamed = iter(
        [
            b'--atlas\r\nContent-Disposition: form-data; name="file"; filename="large.pdf"\r\n'
            b"Content-Type: application/pdf\r\n\r\n%PDF-1.7" + b"x" * 35000,
            b"x" * 35000 + b"\r\n--atlas--\r\n",
        ]
    )
    assert (
        client.post(
            path + "/upload",
            headers={**HEADERS, "Content-Type": "multipart/form-data; boundary=atlas"},
            content=streamed,
        ).status_code
        == 413
    )
    assert not list(settings.source_storage.iterdir())
    with Session(engine) as db, db.begin():
        for item in db.scalars(select(AuthSession)):
            item.expires_at = now() - timedelta(seconds=1)
    assert client.get(path).status_code == 401
    assert upload(client, workspace, payload).status_code == 401


def test_workspace_isolation_and_read_only_member(context):
    client, engine, _, _, workspace = context
    result = upload(client, workspace, pdf_bytes("Private notes"))
    path = source_url(workspace, result.json()["id"])
    with TestClient(client.app) as outsider:
        account = register(outsider, f"outside-{uuid4().hex}@example.com")
        assert account.status_code == 201
        assert outsider.get(path).status_code == 404
        assert outsider.get(source_url(workspace)).status_code == 404
        assert outsider.get(path + "/chunks").status_code == 404
        with Session(engine) as db, db.begin():
            db.add(
                Membership(
                    workspace_id=UUID(workspace), user_id=UUID(account.json()["id"]), role="member"
                )
            )
        assert outsider.get(path).status_code == 200
        assert outsider.get(path + "/chunks").status_code == 200
        assert (
            outsider.delete(
                path, headers={**HEADERS, "Content-Type": "application/json"}
            ).status_code
            == 403
        )
        assert outsider.post(path + "/retry", headers=HEADERS, json={}).status_code == 403
        assert upload(outsider, workspace, pdf_bytes("Forbidden")).status_code == 403
    other = client.post("/workspaces", headers=HEADERS, json={"name": "Other workspace"}).json()
    assert client.get(source_url(other["id"], result.json()["id"])).status_code == 404


def test_permanent_failure_retry_reuses_source_and_is_bounded(context):
    client, _, _, delivery, workspace = context
    item = upload(client, workspace, pdf_bytes("")).json()
    path = source_url(workspace, item["id"])
    run(delivery)
    first = client.get(path).json()
    assert first["status"] == "failed" and first["error_code"] == "no_text"
    assert first["attempts"] == 1
    again = client.post(path + "/retry", headers=HEADERS, json={})
    assert again.status_code == 202 and again.json()["id"] == item["id"]
    run(delivery)
    assert client.get(path).json()["attempts"] == 2
    assert client.post(path + "/retry", headers=HEADERS, json={}).status_code == 409
    assert client.get(path + "/chunks").json()["items"] == []


def test_transient_failure_backoff_and_missing_redis_delivery(context, monkeypatch):
    client, engine, settings, delivery, workspace = context
    monkeypatch.setattr(
        ingestion_jobs,
        "fetch_html",
        lambda *_: (_ for _ in ()).throw(
            IngestionError("fetch_timeout", "The page took too long.", transient=True)
        ),
    )
    response = client.post(
        source_url(workspace) + "/url", headers=HEADERS, json={"url": FIXTURE_URL}
    )
    uid = UUID(response.json()["id"])
    queued = Job.fetch(job_id(uid, 1), connection=delivery.connection, serializer=JSONSerializer)
    queued.delete()
    assert delivery.count == 0
    reconcile(engine, settings, delivery)
    reconcile(engine, settings, delivery)
    assert delivery.count == 1
    run(delivery)
    with Session(engine) as db, db.begin():
        item = db.get(Source, uid)
        assert item.status == "queued" and item.generation == 2 and item.available_at > now()
        item.available_at = now() - timedelta(seconds=1)
    monkeypatch.setattr(ingestion_jobs, "fetch_html", controlled_fetch)
    reconcile(engine, settings, delivery)
    run(delivery)
    ready = client.get(source_url(workspace, uid)).json()
    assert ready["status"] == "ready" and ready["attempts"] == 2
    assert len(client.get(source_url(workspace, uid) + "/chunks").json()["items"]) == 1


def test_failed_commit_exposes_no_partial_chunks(context):
    client, engine, settings, _, workspace = context
    uid = UUID(upload(client, workspace, pdf_bytes("Atomic publication")).json()["id"])
    job = claim(engine, settings, uid, 1)
    result = Extracted([Segment("Atomic publication", 1)], "application/pdf")
    chunks = chunk_text(result.segments, 1200, 150)

    def fail_commit(db):
        if any(isinstance(item, Source) and item.status == "ready" for item in db.dirty):
            raise RuntimeError("test transaction interruption")

    event.listen(Session, "before_commit", fail_commit)
    try:
        with pytest.raises(RuntimeError, match="test transaction interruption"):
            publish(engine, job, result, chunks)
    finally:
        event.remove(Session, "before_commit", fail_commit)
    with Session(engine) as db:
        assert db.get(Source, uid).status == "processing"
        assert (
            db.scalar(
                select(func.count()).select_from(SourceChunk).where(SourceChunk.source_id == uid)
            )
            == 0
        )
    assert publish(engine, job, result, chunks)
    assert not publish(engine, job, result, chunks)


def test_queued_active_and_workspace_deletion_cleanup(context, monkeypatch):
    client, engine, settings, delivery, workspace = context
    active, queued, cascaded = [
        UUID(upload(client, workspace, pdf_bytes(name), f"{name}.pdf").json()["id"])
        for name in ["active", "queued", "cascade"]
    ]
    completed = claim(engine, settings, cascaded, 1)
    result = Extracted([Segment("Completed source", 1)], "application/pdf")
    assert publish(engine, completed, result, chunk_text(result.segments, 1200, 150))
    job = claim(engine, settings, active, 1)
    for uid in [active, queued]:
        assert (
            client.request(
                "DELETE",
                source_url(workspace, uid),
                headers=HEADERS,
                json={},
            ).status_code
            == 204
        )
    assert (
        client.request(
            "DELETE",
            f"/workspaces/{workspace}",
            headers=HEADERS,
            json={"confirmation": "Field notes"},
        ).status_code
        == 204
    )
    result = Extracted([Segment("Late result", 1)], "application/pdf")
    assert not publish(engine, job, result, chunk_text(result.segments, 1200, 150))
    delete_files = ingestion_recovery.delete_files

    def interrupted(root, key):
        delete_files(root, key)
        raise OSError("test interruption after unlink")

    with monkeypatch.context() as patch:
        patch.setattr(ingestion_recovery, "delete_files", interrupted)
        reconcile(engine, settings, delivery)
    with Session(engine) as db:
        for uid in [active, queued, cascaded]:
            assert db.get(Source, uid) is None
            assert db.get(SourceCleanup, uid) is not None
            assert not original_path(settings.source_storage, uid).exists()
    reconcile(engine, settings, delivery)
    assert delivery.count == 0
    with Session(engine) as db:
        assert all(db.get(SourceCleanup, uid) is None for uid in [active, queued, cascaded])
        assert db.scalar(select(func.count()).select_from(SourceChunk)) == 0


def test_orphan_sweep_removes_only_unowned_aged_files(context):
    client, engine, settings, _, workspace = context
    uid = UUID(upload(client, workspace, pdf_bytes("Owned original")).json()["id"])
    owned = original_path(settings.source_storage, uid)
    orphan = settings.source_storage / f"{uuid4().hex}.part"
    orphan.write_bytes(b"interrupted upload")
    expired = time() - settings.orphan_retention_seconds - 30
    for path in [owned, orphan]:
        os.utime(path, (expired, expired))
    sweep_orphans(engine, settings)
    assert owned.exists() and not orphan.exists()


@pytest.mark.skipif(os.name != "posix", reason="Run the process-group crash test in Linux Docker")
def test_killed_rq_worker_recovers_from_stale_claim(context):
    client, engine, settings, delivery, workspace = context
    uid = UUID(upload(client, workspace, pdf_bytes("Recovered field note")).json()["id"])
    with engine.connect() as connection:
        schema = connection.scalar(text("select current_schema()"))
    url = engine.url.update_query_dict({"options": f"-csearch_path={schema}"})
    env = {
        **os.environ,
        "ATLAS_DATABASE_URL": url.render_as_string(hide_password=False),
        "ATLAS_REDIS_URL": settings.redis_url,
        "ATLAS_SOURCE_STORAGE": str(settings.source_storage),
        "ATLAS_TEST_QUEUE": delivery.name,
        "ATLAS_TEST_BLOCK_EXTRACTION": "1",
        "ATLAS_JOB_TIMEOUT_SECONDS": "5",
    }
    child = subprocess.Popen(
        [sys.executable, str(Path(__file__).with_name("fixture_worker.py"))],
        env=env,
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = monotonic() + 10
        while monotonic() < deadline:
            with Session(engine) as db:
                if db.get(Source, uid).status == "processing":
                    break
            assert child.poll() is None
            sleep(0.05)
        else:
            pytest.fail("The disposable RQ worker did not claim its job")
    finally:
        os.killpg(child.pid, signal.SIGKILL)
        child.wait(timeout=5)
    assert child.returncode == -signal.SIGKILL
    with Session(engine) as db, db.begin():
        item = db.get(Source, uid)
        assert item.status == "processing" and item.attempts == 1
        # Advance the lease clock after the real kill to avoid a 20s test delay.
        item.lease_until = now() - timedelta(seconds=1)
    reconcile(engine, settings, delivery)
    with Session(engine) as db, db.begin():
        item = db.get(Source, uid)
        assert item.status == "queued" and item.generation == 2
        item.available_at = now() - timedelta(seconds=1)
    reconcile(engine, settings, delivery)
    run(delivery)
    path = source_url(workspace, uid)
    assert client.get(path).json()["status"] == "ready"
    assert client.get(path).json()["attempts"] == 2
    assert len(client.get(path + "/chunks").json()["items"]) == 1


def test_workspace_and_processing_capacity(context):
    client, engine, settings, delivery, workspace = context
    settings.max_pending_sources = 1
    first = upload(client, workspace, pdf_bytes("First document"))
    assert first.status_code == 202
    assert upload(client, workspace, pdf_bytes("Pending limit")).status_code == 409
    another = client.post("/workspaces", headers=HEADERS, json={"name": "Other workspace"}).json()[
        "id"
    ]
    second = upload(client, another, pdf_bytes("Other document"))
    assert second.status_code == 202
    first_id = UUID(first.json()["id"])
    second_id = UUID(second.json()["id"])
    job = claim(engine, settings, first_id, 1)
    assert job is not None
    assert claim(engine, settings, second_id, 1) is None
    result = Extracted([Segment("First document", 1)], "application/pdf")
    assert publish(engine, job, result, chunk_text(result.segments, 1200, 150))
    run(delivery)
    assert client.get(source_url(another, second_id)).json()["status"] == "ready"
    settings.max_workspace_sources = 1
    assert upload(client, workspace, pdf_bytes("Total limit")).status_code == 409

def test_partial_multipart_never_publishes_and_closes_spool(context, monkeypatch):
    from tempfile import SpooledTemporaryFile

    client, _, settings, _, workspace = context
    files = []

    def spool(**options):
        file = SpooledTemporaryFile(**options)
        files.append(file)
        return file

    monkeypatch.setattr("starlette.formparsers.SpooledTemporaryFile", spool)
    headers = {**HEADERS, "Content-Type": "multipart/form-data; boundary=atlas-test"}
    opening = (
        b'--atlas-test\r\nContent-Disposition: form-data; name="file"; filename="ok.pdf"'
        b"\r\n\r\n"
    )
    pdf = pdf_bytes("A valid PDF with an incomplete multipart envelope.")
    path = source_url(workspace) + "/upload"
    # A new boundary with no following part headers used to accept this form.
    rejected = client.post(path, headers=headers, content=opening + pdf + b"\r\n--atlas-test\r\n")
    assert rejected.status_code == 400
    assert files and all(file.closed for file in files)
    assert not list(settings.source_storage.glob("*.pdf"))

    import asyncio

    from fastapi import HTTPException, Request

    from atlas_api.source_routes import read_upload

    blocks = iter([opening + b"%PDF-1.7\n", b"x" * (1024 * 1024)])

    async def receive():
        return {"type": "http.request", "body": next(blocks), "more_body": True}

    request = Request(
        {"type": "http", "headers": [(b"content-type", headers["Content-Type"].encode())]},
        receive,
    )
    with pytest.raises(HTTPException) as failure:
        asyncio.run(read_upload(request, 1024))
    assert failure.value.status_code == 413
    assert len(files) == 2 and all(file.closed for file in files)
    assert upload(client, workspace, pdf, "../ok.pdf").status_code == 202

@pytest.mark.parametrize("origin", [None, "null", "http://localhost.example:3000",
                                    "http://localhost:3001"])
def test_json_and_multipart_reject_foreign_origins(context, origin):
    client, _, settings, _, workspace = context
    headers = {"X-Atlas-CSRF": "1"}
    if origin is not None:
        headers["Origin"] = origin
    base = source_url(workspace)
    pdf = pdf_bytes("Legitimate PDF payload.")
    url = {"url": "https://example.org/document"}
    assert client.post(base + "/url", headers=headers, json=url).status_code == 403
    assert upload(client, workspace, pdf, headers=headers).status_code == 403
    assert not list(settings.source_storage.glob("*.pdf"))
    assert client.post(base + "/url", headers=HEADERS, json=url).status_code == 202
    assert upload(client, workspace, pdf).status_code == 202
