"""Bounded private reranking client. Failures have explicit, content-free reasons."""

import json
from typing import Protocol

import anyio
import httpx

from atlas_api.rerank_profile import MAX_CANDIDATES, MODEL, REVISION, TIMEOUT_SECONDS, valid_scores

MAX_RESPONSE_BYTES = 4096


class RerankUnavailable(Exception):
    def __init__(self, reason: str = "unavailable") -> None:
        self.reason = (
            reason
            if reason in {"unavailable", "timeout", "invalid_response", "not_configured"}
            else "unavailable"
        )
        super().__init__(self.reason)


class Reranker(Protocol):
    def score(self, query: str, texts: list[str]) -> list[float]: ...


def validated_scores(scores: object, count: int) -> list[float]:
    if not valid_scores(scores, count):
        raise RerankUnavailable("invalid_response")
    return [float(score) for score in scores]


class HttpReranker:
    def __init__(self, url: str) -> None:
        self.url = url.rstrip("/")

    def validate(self, body: bytearray, count: int) -> list[float]:
        try:
            data = json.loads(body)
        except (ValueError, RecursionError) as exc:
            raise RerankUnavailable("invalid_response") from exc
        if (
            not isinstance(data, dict)
            or data.get("model") != MODEL
            or data.get("revision") != REVISION
        ):
            raise RerankUnavailable("invalid_response")
        return validated_scores(data.get("scores"), count)

    async def ascore(self, query: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        if len(texts) > MAX_CANDIDATES:
            raise ValueError("Too many reranking candidates")
        if not self.url:
            raise RerankUnavailable("not_configured")
        try:
            with anyio.fail_after(TIMEOUT_SECONDS):
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(TIMEOUT_SECONDS, connect=0.5), trust_env=False
                ) as client, client.stream(
                    "POST",
                    self.url + "/rank",
                    headers={"Accept-Encoding": "identity"},
                    json={"revision": REVISION, "query": query, "texts": texts},
                ) as response:
                    response.raise_for_status()
                    body = bytearray()
                    async for chunk in response.aiter_raw(chunk_size=MAX_RESPONSE_BYTES):
                        if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                            raise RerankUnavailable("invalid_response")
                        body.extend(chunk)
                    return self.validate(body, len(texts))
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise RerankUnavailable("timeout") from exc
        except httpx.HTTPError as exc:
            raise RerankUnavailable("unavailable") from exc

    def score(self, query: str, texts: list[str]) -> list[float]:
        return anyio.run(self.ascore, query, texts)


class ThreadReranker:
    """Bridge DB worker threads to cancellation-aware private HTTP on the request loop."""

    def __init__(self, provider: HttpReranker) -> None:
        self.provider = provider

    def score(self, query: str, texts: list[str]) -> list[float]:
        anyio.from_thread.check_cancelled()
        result = anyio.from_thread.run(self.provider.ascore, query, texts)
        anyio.from_thread.check_cancelled()
        return result
