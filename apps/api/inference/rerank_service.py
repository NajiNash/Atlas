"""Single resident CPU cross-encoder, isolated from embedding/indexing and Qwen."""

import asyncio
import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic
from typing import Annotated

import anyio
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from atlas_api.embedding_profile import MAX_QUERY_CHARS
from atlas_api.rerank_profile import (
    BATCH_SIZE,
    MAX_CANDIDATES,
    MAX_TEXT_CHARS,
    MAX_TOKENS,
    MODEL,
    REVISION,
    TIMEOUT_SECONDS,
    valid_scores,
)

FILES = ["config.json", "model.safetensors", "tokenizer.json", "tokenizer_config.json", "vocab.txt"]
logger = logging.getLogger("atlas.reranker")


def score_batch(
    score: Callable[[str, list[str]], list[float]], query: str, texts: list[str],
) -> list[float] | None:
    try:
        return score(query, texts)
    except (RuntimeError, ValueError, OverflowError, asyncio.CancelledError):
        logger.warning("reranker_batch_failed category=model_error size=%d", len(texts))
    except Exception:
        logger.error("reranker_batch_failed category=unexpected_model_error size=%d", len(texts))
    # Keep private exceptions out of the task result even if its caller has gone away.
    return None


class LocalReranker:
    def __init__(self) -> None:
        import torch
        from huggingface_hub import snapshot_download
        from huggingface_hub.errors import LocalEntryNotFoundError
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.torch = torch
        torch.set_num_threads(2)
        torch.set_num_interop_threads(1)
        try:
            snapshot = snapshot_download(
                MODEL, revision=REVISION, allow_patterns=FILES, local_files_only=True
            )
            if not all((Path(snapshot) / file).is_file() for file in FILES):
                raise LocalEntryNotFoundError("Incomplete model snapshot")
        except LocalEntryNotFoundError:
            snapshot = snapshot_download(MODEL, revision=REVISION, allow_patterns=FILES)
        if not all((Path(snapshot) / file).is_file() for file in FILES):
            raise RuntimeError("Incomplete reranker snapshot")
        self.tokenizer = AutoTokenizer.from_pretrained(
            snapshot, local_files_only=True, trust_remote_code=False
        )
        self.model = (
            AutoModelForSequenceClassification.from_pretrained(
                snapshot,
                local_files_only=True,
                trust_remote_code=False,
                use_safetensors=True,
            )
            .eval()
            .to("cpu")
        )

    def score(self, query: str, texts: list[str]) -> list[float]:
        query_ids = self.tokenizer.encode(
            query, add_special_tokens=False, truncation=True, max_length=128
        )
        query = self.tokenizer.decode(query_ids, skip_special_tokens=True)
        features = self.tokenizer(
            [query] * len(texts),
            texts,
            padding=True,
            truncation="only_second",
            max_length=MAX_TOKENS,
            return_tensors="pt",
        )
        with self.torch.inference_mode():
            return self.model(**features).logits.flatten().tolist()


class RankInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str
    query: Annotated[str, Field(min_length=1, max_length=MAX_QUERY_CHARS)]
    texts: list[Annotated[str, Field(min_length=1, max_length=MAX_TEXT_CHARS)]] = Field(
        min_length=1,
        max_length=MAX_CANDIDATES,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.model = await anyio.to_thread.run_sync(LocalReranker)
    app.state.slot = asyncio.Lock()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/ready")
def ready() -> dict:
    return {"model": MODEL, "revision": REVISION}


@app.post("/rank")
async def rank(body: RankInput, request: Request) -> dict:
    if body.revision != REVISION:
        raise HTTPException(409, "Incompatible reranker revision")
    slot = request.app.state.slot
    # No inference queue: a disconnected caller cannot leave queued model work.
    if slot.locked():
        raise HTTPException(503, "Reranking is busy")
    async with slot:
        started = monotonic()
        scores = []
        for offset in range(0, len(body.texts), BATCH_SIZE):
            if await request.is_disconnected():
                raise HTTPException(499, "Request cancelled")
            if monotonic() - started >= TIMEOUT_SECONDS - 0.5:
                raise HTTPException(503, "Reranking deadline exceeded")
            batch_texts = body.texts[offset : offset + BATCH_SIZE]
            # Keep the slot until this CPU batch stops, including ASGI task cancellation.
            batch = asyncio.create_task(anyio.to_thread.run_sync(
                score_batch, request.app.state.model.score, body.query, batch_texts,
            ))
            try:
                batch_scores = await asyncio.shield(batch)
            except asyncio.CancelledError:
                with anyio.CancelScope(shield=True):
                    # Waiting on the task set leaves the batch alive on every
                    # subsequent Task.cancel(), including during server shutdown.
                    while not batch.done():
                        try:
                            await asyncio.wait({batch})
                        except asyncio.CancelledError:
                            continue
                    if not batch.cancelled() and batch.exception() is not None:
                        logger.error(
                            "reranker_batch_failed category=abandoned_worker_error size=%d",
                            len(batch_texts),
                        )
                raise
            except Exception:
                logger.error(
                    "reranker_batch_failed category=worker_error size=%d", len(batch_texts)
                )
                raise HTTPException(503, "Reranking is unavailable") from None
            if await request.is_disconnected():
                raise HTTPException(499, "Request cancelled")
            if monotonic() - started >= TIMEOUT_SECONDS:
                raise HTTPException(503, "Reranking deadline exceeded")
            if batch_scores is None:
                raise HTTPException(503, "Reranking is unavailable")
            if not valid_scores(batch_scores, len(batch_texts)):
                raise HTTPException(503, "Reranking produced invalid scores")
            scores.extend(batch_scores)
        return {"model": MODEL, "revision": REVISION, "scores": scores}
