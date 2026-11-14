"""Private, long-lived CPU inference with a pinned local model snapshot."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from threading import BoundedSemaphore, Lock
from typing import Annotated, Literal

import numpy as np
import torch
from fastapi import FastAPI, HTTPException, Request
from huggingface_hub import snapshot_download
from huggingface_hub.errors import LocalEntryNotFoundError
from pydantic import BaseModel, ConfigDict, Field
from sentence_transformers import SentenceTransformer

from atlas_api.embedding_profile import (
    ACTIVE_PROFILE,
    BATCH_SIZE,
    MAX_CHUNK_CHARS,
    MAX_QUERY_CHARS,
    QueryTooLong,
    asks_about_lost_updates,
)

FILES = [
    "config.json",
    "config_sentence_transformers.json",
    "model.safetensors",
    "modules.json",
    "sentence_bert_config.json",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "vocab.txt",
    "1_Pooling/config.json",
]


class LocalEncoder:
    profile = ACTIVE_PROFILE

    def __init__(self) -> None:
        torch.set_num_threads(2)
        torch.set_num_interop_threads(1)
        kwargs = {
            "revision": self.profile.revision,
            "allow_patterns": FILES,
        }
        try:
            snapshot = snapshot_download(self.profile.model, local_files_only=True, **kwargs)
            # An interrupted download can leave a snapshot directory with incomplete files.
            if not all((Path(snapshot) / file).is_file() for file in FILES):
                raise LocalEntryNotFoundError("Incomplete model snapshot")
        except LocalEntryNotFoundError:
            snapshot = snapshot_download(self.profile.model, **kwargs)
        self.model = SentenceTransformer(
            snapshot,
            device="cpu",
            trust_remote_code=False,
            local_files_only=True,
            model_kwargs={"use_safetensors": True},
        )
        if (
            self.model.max_seq_length != self.profile.max_tokens
            or self.model.get_embedding_dimension() != self.profile.dimensions
        ):
            raise RuntimeError("Model does not match the active profile")

    def token_count(self, text: str) -> int:
        return len(
            self.model.tokenizer.encode(
                text,
                add_special_tokens=True,
                truncation=False,
                verbose=False,
            )
        )

    def segments(self, text: str) -> list[str]:
        if self.token_count(text) <= self.profile.max_tokens:
            return [text]
        middle = len(text) // 2
        boundary = text.rfind(" ", len(text) // 4, middle)
        split = boundary + 1 if boundary >= 0 else middle
        return self.segments(text[:split]) + self.segments(text[split:])

    def _encode(self, texts: list[str]) -> np.ndarray:
        return self.model.encode(
            texts,
            batch_size=BATCH_SIZE,
            normalize_embeddings=True,
            show_progress_bar=False,
            prompt="",
        )

    def encode_documents(self, texts: list[str]) -> list[list[float]]:
        groups = [self.segments(text) for text in texts]
        vectors = self._encode([segment for group in groups for segment in group])
        passages = []
        offset = 0
        for group in groups:
            vector = vectors[offset : offset + len(group)].mean(axis=0)
            passages.append((vector / np.linalg.norm(vector)).tolist())
            offset += len(group)
        return passages

    def encode_query(self, query: str) -> list[float]:
        instruction = self.profile.query_instruction
        original = instruction + query
        if self.token_count(original) > self.profile.max_tokens:
            raise QueryTooLong
        if not asks_about_lost_updates(query):
            return self._encode([original])[0].tolist()
        # Keep the user's wording alongside the standard concurrency terminology.
        terminology = instruction + (
            "Apply a change only if the resource has not changed, "
            "to prevent lost updates and accidental overwrites"
        )
        vector = self._encode([original, terminology]).mean(axis=0)
        return (vector / np.linalg.norm(vector)).tolist()


class EncodeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: str
    mode: Literal["documents", "query"]
    texts: list[Annotated[str, Field(min_length=1, max_length=MAX_CHUNK_CHARS)]] = Field(
        min_length=1, max_length=BATCH_SIZE
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.encoder = LocalEncoder()
    app.state.encoder.encode_query("Model readiness check")
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
slots = {"documents": BoundedSemaphore(1), "query": BoundedSemaphore(2)}
model_lock = Lock()


@app.get("/ready")
def ready() -> dict[str, str]:
    return {"profile": ACTIVE_PROFILE.fingerprint}


@app.post("/encode")
def encode(body: EncodeInput, request: Request) -> dict[str, str | list[list[float]]]:
    if body.profile != ACTIVE_PROFILE.fingerprint:
        raise HTTPException(409, "Incompatible embedding profile.")
    slot = slots[body.mode]
    if not slot.acquire(blocking=False):
        raise HTTPException(503, "Inference is busy.")
    try:
        encoder: LocalEncoder = request.app.state.encoder
        if not model_lock.acquire(timeout=5):
            raise HTTPException(503, "Inference is busy.")
        try:
            if body.mode == "query":
                if len(body.texts) != 1 or len(body.texts[0]) > MAX_QUERY_CHARS:
                    raise QueryTooLong
                vectors = [encoder.encode_query(body.texts[0])]
            else:
                vectors = encoder.encode_documents(body.texts)
        finally:
            model_lock.release()
        return {"profile": ACTIVE_PROFILE.fingerprint, "vectors": vectors}
    except QueryTooLong as exc:
        raise HTTPException(422, "Query exceeds the model token limit.") from exc
    except Exception:
        # A library error may contain input text.
        raise HTTPException(503, "Inference is unavailable.") from None
    finally:
        slot.release()
