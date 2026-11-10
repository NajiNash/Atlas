"""Bounded private reranking client. Failures have explicit, content-free reasons."""

from math import isfinite
from typing import Protocol

import anyio
import httpx

from atlas_api.rerank_profile import MAX_CANDIDATES, MODEL, REVISION, TIMEOUT_SECONDS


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


class HttpReranker:
    def __init__(self, url: str) -> None:
        self.url = url.rstrip("/")

    def validate(self, data: dict, count: int) -> list[float]:
        scores = data["scores"]
        if (
            data["model"] != MODEL
            or data["revision"] != REVISION
            or len(scores) != count
            or any(type(score) not in (float, int) or not isfinite(score) for score in scores)
        ):
            raise RerankUnavailable("invalid_response")
        return scores

    async def ascore(self, query: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        if len(texts) > MAX_CANDIDATES:
            raise ValueError("Too many reranking candidates")
        if not self.url:
            raise RerankUnavailable("not_configured")
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(TIMEOUT_SECONDS, connect=0.5), trust_env=False
            ) as client:
                response = await client.post(
                    self.url + "/rank",
                    json={
                        "revision": REVISION,
                        "query": query,
                        "texts": texts,
                    },
                )
                response.raise_for_status()
                return self.validate(response.json(), len(texts))
        except httpx.TimeoutException as exc:
            raise RerankUnavailable("timeout") from exc
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            raise RerankUnavailable("unavailable") from exc

    def score(self, query: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        if len(texts) > MAX_CANDIDATES:
            raise ValueError("Too many reranking candidates")
        if not self.url:
            raise RerankUnavailable("not_configured")
        try:
            response = httpx.post(
                self.url + "/rank",
                json={"revision": REVISION, "query": query, "texts": texts},
                timeout=httpx.Timeout(TIMEOUT_SECONDS, connect=0.5),
                trust_env=False,
            )
            response.raise_for_status()
            return self.validate(response.json(), len(texts))
        except httpx.TimeoutException as exc:
            raise RerankUnavailable("timeout") from exc
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            raise RerankUnavailable("unavailable") from exc


class ThreadReranker:
    """Bridge DB worker threads to cancellation-aware private HTTP on the request loop."""

    def __init__(self, provider: HttpReranker) -> None:
        self.provider = provider

    def score(self, query: str, texts: list[str]) -> list[float]:
        anyio.from_thread.check_cancelled()
        result = anyio.from_thread.run(self.provider.ascore, query, texts)
        anyio.from_thread.check_cancelled()
        return result
