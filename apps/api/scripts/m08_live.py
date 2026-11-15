"""Execute M08 cases against an explicitly identified disposable Atlas stack."""

import hashlib
import json
import sys
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from time import monotonic, perf_counter, sleep
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from atlas_api.chat_models import ChatTurn
from atlas_api.config import get_settings
from atlas_api.database import make_engine
from atlas_api.embedding_profile import ACTIVE_PROFILE
from atlas_api.embedding_provider import HttpEmbeddingProvider
from atlas_api.hybrid_retrieval import candidates
from atlas_api.ingestion_jobs import Claim, publish
from atlas_api.models import now
from atlas_api.rerank_profile import MODEL as RERANK_MODEL
from atlas_api.rerank_profile import REVISION as RERANK_REVISION
from atlas_api.retrieval import rank_passages
from atlas_api.source_extract import extract_html
from atlas_api.source_models import Source, SourceChunk
from atlas_api.source_text import chunk_text

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from pdf_fixture import pdf_bytes  # noqa: E402

FIXTURE_INDEX_TIMEOUT_SECONDS = 600


class EvaluationError(Exception):
    """A safe failure category for the report."""


def check_origin(value: str, *, proxy: bool = False, compose_host: str | None = None) -> None:
    url = urlsplit(value)
    if (
        url.scheme != "http"
        or (url.hostname not in {"localhost", "127.0.0.1", "::1"}
            and (not compose_host or url.hostname != compose_host))
        or not url.port
        or url.username
        or url.password
        or url.path.rstrip("/") not in ({"", "/api/atlas"} if proxy else {""})
        or url.query
        or url.fragment
    ):
        raise EvaluationError("explicit_loopback_origin_required")


def verify_target(client: httpx.Client, stack_id: UUID) -> None:
    response = client.get("/test/research-stack", follow_redirects=False)
    try:
        matches = response.status_code == 200 and response.json() == {"stack_id": str(stack_id)}
    except ValueError:
        matches = False
    if not matches:
        raise EvaluationError("disposable_api_identity_mismatch")


class Live:
    def __init__(self, dataset: dict, url: str, stack_id: UUID, rfc: Path, origin: str,
                 *, compose_proxy: bool = False):
        check_origin(url, proxy=True, compose_host="web" if compose_proxy else None)
        check_origin(origin)
        self.dataset = dataset
        self.settings = get_settings()
        self.engine = make_engine(self.settings)
        expected = f"atlas-m07-{stack_id.hex}"

        @event.listens_for(self.engine, "connect")
        def verify_database(connection, _record):
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_setting('cluster_name')")
                if cursor.fetchone() != (expected,):
                    raise EvaluationError("disposable_database_identity_mismatch")
            connection.rollback()

        self.client = httpx.Client(
            base_url=url,
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(190, connect=3),
            headers={"Origin": origin, "X-Atlas-CSRF": "1"},
        )
        self.stack_id = stack_id
        self.encoder = HttpEmbeddingProvider(self.settings.embedding_url)
        self.rfc = rfc
        self.base = None
        self.ids = {}
        self.live = {}

    def request(self, method: str, path: str, **kwargs):
        response = self.client.request(method, path, **kwargs)
        if not response.is_success:
            raise EvaluationError(f"http_{response.status_code}")
        return response.json() if response.content else None

    def verify(self) -> None:
        verify_target(self.client, self.stack_id)
        with self.engine.connect():
            pass

    def setup(self, sources: set[str]) -> dict:
        self.verify()
        spec = self.dataset["rfc"]
        if "rfc" in sources:
            raw = self.rfc.read_bytes()
            if hashlib.sha256(raw).hexdigest() != spec["sha256"]:
                raise EvaluationError("rfc_checksum_mismatch")
            extracted = extract_html(raw, spec["url"], "text/html", self.settings)
            chunks = chunk_text(extracted.segments, spec["chunk_chars"], spec["chunk_overlap"])
            if len(chunks) != spec["chunk_count"]:
                raise EvaluationError("rfc_chunk_count_mismatch")
        self.request(
            "POST",
            "/auth/register",
            json={
                "email": f"m08-{uuid4().hex}@example.com",
                "password": uuid4().hex,
            },
        )
        workspace = self.request("POST", "/workspaces", json={"name": "Disposable M08 evaluation"})
        self.workspace, self.user = UUID(workspace["id"]), UUID(workspace["owner_id"])
        self.base = f"/workspaces/{self.workspace}"
        if "rfc" in sources:
            # Feed frozen bytes through normal publication without scheduling a mutable URL fetch.
            with Session(self.engine) as db, db.begin():
                source = Source(
                    workspace_id=self.workspace,
                    kind="url",
                    title=extracted.title or "RFC",
                    original_url=spec["url"],
                    status="processing",
                    lease_until=now() + timedelta(seconds=30),
                )
                db.add(source)
                db.flush()
                self.ids["rfc"] = source.id
            job = Claim(
                self.ids["rfc"], 1, "url", None, spec["url"], attempt=0, queue_seconds=None,
            )
            if not publish(self.engine, job, extracted, chunks):
                raise EvaluationError("rfc_publication_failed")
        for key, fixture in self.dataset["sources"].items():
            if key not in sources:
                continue
            result = self.request(
                "POST",
                self.base + "/sources/upload",
                files={
                    "file": (
                        fixture["title"] + ".pdf",
                        pdf_bytes(*fixture["pages"]),
                        "application/pdf",
                    ),
                },
            )
            self.ids[key] = UUID(result["id"])
        deadline = monotonic() + FIXTURE_INDEX_TIMEOUT_SECONDS
        pending = set(self.ids.values())
        while pending and monotonic() < deadline:
            for source_id in tuple(pending):
                result = self.request("GET", f"{self.base}/sources/{source_id}")
                index = (result.get("indexing") or {}).get("status")
                if result["status"] == "failed" or index == "failed":
                    raise EvaluationError("fixture_index_failed")
                if index == "indexed":
                    pending.remove(source_id)
            if pending:
                sleep(1)
        if pending:
            raise EvaluationError("fixture_index_timeout")
        names = {value: key for key, value in self.ids.items()}
        with Session(self.engine) as db:
            for chunk in db.scalars(select(SourceChunk).where(SourceChunk.source_id.in_(names))):
                self.live[str(chunk.id)] = {
                    "evidence_id": f"{names[chunk.source_id]}:{chunk.ordinal}",
                    "source_id": str(chunk.source_id),
                    "ordinal": chunk.ordinal,
                    "page_number": chunk.page_number,
                    "text": chunk.text,
                }
        if "primary" in sources:
            primary = next(x for x in self.live.values() if x["evidence_id"] == "primary:0")
            if len(primary["text"]) != 4000:
                raise EvaluationError("primary_fixture_requires_4000_character_chunk")
        model = self.request("GET", self.base + "/chat/config")
        return {
            "provider": model.get("provider"),
            "model": model.get("model"),
            "revision": model.get("revision") or "unknown",
            "model_available": model["available"],
            "embedding": asdict(ACTIVE_PROFILE),
            "reranker": {"model": RERANK_MODEL, "revision": RERANK_REVISION}
            if self.settings.rerank_url
            else None,
            "context_tokens": model.get("context_tokens"),
            "output_tokens": model.get("output_tokens"),
            "chunk_chars": self.settings.chunk_chars,
            "chunk_overlap": self.settings.chunk_overlap,
            "research_deadline_seconds": self.settings.research_deadline_seconds,
            "llm_timeout_seconds": self.settings.llm_timeout_seconds,
            "llm_temperature": self.settings.llm_temperature,
            "warmup": "no runner warmup; existing service state is uncontrolled",
        }

    def evidence_ids(self, chunks: list[str]) -> list[str]:
        return [self.live.get(key, {}).get("evidence_id", "unknown") for key in chunks]

    def retrieve(self, case: dict, mode: str) -> tuple[list[str], str, float]:
        scope = [self.ids["rfc"]]
        start = perf_counter()
        if mode == "reranked":
            response = self.client.post(
                self.base + "/search",
                json={
                    "query": case["query"],
                    "source_ids": [str(scope[0])],
                    "limit": 5,
                },
            )
            if not response.is_success:
                raise EvaluationError(f"http_{response.status_code}")
            ranked = [item["chunk_id"] for item in response.json()["items"]]
            status = response.headers.get("x-atlas-rerank", "unknown")
        else:
            vector = self.encoder.encode_query(case["query"])
            with Session(self.engine) as db:
                result = (
                    rank_passages(db, self.user, self.workspace, vector, 5, scope)
                    if mode == "semantic"
                    else candidates(db, self.user, self.workspace, case["query"], vector, scope)
                )
            ranked = [str(item.chunk_id) for item in result.items[:5]]
            status = "not_requested"
        return self.evidence_ids(ranked), status, perf_counter() - start

    def generate(self, case: dict) -> dict:
        start = perf_counter()
        body = {
            "question": case["question"],
            "request_id": str(uuid4()),
            "source_ids": [str(self.ids[key]) for key in case["sources"]],
        }
        if case["path"] == "research":
            run = self.request("POST", self.base + "/research-runs", json=body)
            path = f"{self.base}/research-runs/{run['id']}"
            deadline = monotonic() + self.settings.research_deadline_seconds + 15
            while monotonic() < deadline:
                run = self.request("GET", path)
                if run["status"] in {"completed", "failed", "cancelled", "insufficient_evidence"}:
                    break
                sleep(1)
            report = run.get("report") or {}
            return {
                **run,
                "trace": bool(run.get("stages")),
                "seconds": perf_counter() - start,
                "claims": report.get("answer", []) + report.get("findings", []),
            }
        conversation = self.request("POST", self.base + "/conversations", json={})
        body["conversation_id"] = conversation["id"]
        stream_start = perf_counter()
        first = None
        stream_first = None
        terminal = None
        stream_error = None
        with self.client.stream("POST", self.base + "/chat/stream", json=body) as response:
            if not response.is_success:
                raise EvaluationError(f"http_{response.status_code}")
            for line in response.iter_lines():
                if not line.startswith("data: "):
                    continue
                item = json.loads(line[6:])
                if item["type"] == "delta" and item.get("text", "").strip() and first is None:
                    delta_at = perf_counter()
                    first = delta_at - start
                    stream_first = delta_at - stream_start
                if item["type"] in {"done", "error"}:
                    terminal = item["type"]
                if item["type"] == "error":
                    stream_error = item.get("code")
        stream_seconds = perf_counter() - stream_start
        history = self.request("GET", f"{self.base}/conversations/{conversation['id']}")
        turn = history["turns"][-1]
        with Session(self.engine) as db:
            trace = db.get(ChatTurn, UUID(turn["id"])).retrieval_metadata
        contexts = self.evidence_ids(trace.get("direct_context_chunks", []))
        return {
            **turn,
            "strategy": trace.get("retrieval_strategy"),
            "trace": terminal == "done" and bool(trace.get("retrieval_strategy")),
            "stream_terminal": terminal,
            "stream_error": stream_error,
            "context_sources": sorted({key.split(":")[0] for key in contexts}),
            "context_evidence": contexts,
            "rerank_status": trace.get("rerank_status"),
            "seconds": perf_counter() - start,
            "first_output_seconds": first,
            "stream_first_output_seconds": stream_first,
            "stream_seconds": stream_seconds,
        }

    def close(self) -> None:
        try:
            if self.base:
                self.request(
                    "DELETE", self.base, json={"confirmation": "Disposable M08 evaluation"}
                )
        finally:
            self.client.close()
            self.engine.dispose()
