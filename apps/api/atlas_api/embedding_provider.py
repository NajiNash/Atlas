"""Bounded client for the private inference process."""

from math import isclose, isfinite
from typing import Protocol

import httpx

from atlas_api.embedding_profile import ACTIVE_PROFILE, Profile, QueryTooLong


class InferenceUnavailable(Exception):
    pass


class EmbeddingProvider(Protocol):
    profile: Profile

    def encode_documents(self, texts: list[str]) -> list[list[float]]: ...
    def encode_query(self, query: str) -> list[float]: ...


class HttpEmbeddingProvider:
    profile = ACTIVE_PROFILE

    def __init__(self, url: str) -> None:
        self.url = url.rstrip("/")

    def encode_documents(self, texts: list[str]) -> list[list[float]]:
        return self._encode("documents", texts)

    def encode_query(self, query: str) -> list[float]:
        return self._encode("query", [query])[0]

    def _encode(self, mode: str, texts: list[str]) -> list[list[float]]:
        if not self.url:
            raise InferenceUnavailable
        try:
            response = httpx.post(
                f"{self.url}/encode",
                json={"profile": self.profile.fingerprint, "mode": mode, "texts": texts},
                timeout=httpx.Timeout(6 if mode == "query" else 15, connect=2),
                trust_env=False,
            )
            if mode == "query" and response.status_code == 422:
                raise QueryTooLong
            response.raise_for_status()
            payload = response.json()
            vectors = payload["vectors"]
            if payload["profile"] != self.profile.fingerprint or len(vectors) != len(texts):
                raise InferenceUnavailable
            for vector in vectors:
                if (
                    len(vector) != self.profile.dimensions
                    or not all(type(value) in (float, int) and isfinite(value) for value in vector)
                    or not isclose(sum(value * value for value in vector), 1, abs_tol=0.002)
                ):
                    raise InferenceUnavailable
            return vectors
        except (httpx.HTTPError, ValueError, OverflowError, KeyError, TypeError) as exc:
            raise InferenceUnavailable from exc
