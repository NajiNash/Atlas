"""Streaming adapters with bounded inputs, private credentials, and safe errors."""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from atlas_api.config import Settings

QWEN_DIGEST = "sha256:359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7"
MAX_ANSWER_CHARS = 10000


class GenerationError(Exception):
    def __init__(self, code: str = "model_unavailable") -> None:
        self.code = code
        super().__init__(code)


@dataclass
class Generation:
    text: str = ""
    usage: dict[str, int] = field(default_factory=dict)


class LLMProvider(Protocol):
    def identity(self) -> dict[str, str | int]: ...
    async def check(self) -> None: ...
    def stream(self, messages: list[dict[str, str]], result: Generation) -> AsyncIterator[str]: ...


def token_bound(messages: list[dict[str, str]]) -> int:
    """UTF-8 bytes bound BPE text tokens conservatively, plus template overhead."""
    return sum(len(message["content"].encode("utf-8")) + 128 for message in messages) + 128


class HTTPProvider:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self.client = client or httpx.AsyncClient(
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(30, connect=3),
            limits=httpx.Limits(max_connections=2),
        )

    def identity(self) -> dict[str, str | int]:
        return {
            "provider": self.settings.llm_provider,
            "model": self.settings.llm_model,
            "context_tokens": self.settings.llm_context_tokens,
            "output_tokens": self.settings.llm_output_tokens,
        }

    async def check(self) -> None:
        if self.settings.llm_provider == "hosted":
            return
        try:
            response = await self.client.get(f"{self.settings.llm_url}/api/tags", timeout=3)
            response.raise_for_status()
            expected = self.settings.llm_digest
            if not expected and self.settings.llm_model == "qwen3:4b":
                expected = QWEN_DIGEST
            if not expected or not any(
                item["name"] == self.settings.llm_model
                and item["digest"].removeprefix("sha256:") == expected.removeprefix("sha256:")
                for item in response.json()["models"]
            ):
                raise GenerationError("model_not_ready")
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise GenerationError() from exc

    async def stream(
        self, messages: list[dict[str, str]], result: Generation
    ) -> AsyncIterator[str]:
        settings = self.settings
        if token_bound(messages) + settings.llm_output_tokens > settings.llm_context_tokens:
            raise GenerationError("context_limit")
        local = settings.llm_provider == "ollama"
        headers = (
            {} if local else {"Authorization": f"Bearer {settings.llm_api_key.get_secret_value()}"}
        )
        payload = {
            "model": settings.llm_model,
            "messages": messages,
            "stream": True,
        }
        if local:
            payload.update(
                think=False,
                keep_alive="30m",
                options={
                    "temperature": settings.llm_temperature,
                    "num_ctx": settings.llm_context_tokens,
                    "num_predict": settings.llm_output_tokens,
                    "num_thread": 4,
                    "seed": 17,
                },
            )
        else:
            payload.update(
                temperature=settings.llm_temperature,
                max_tokens=settings.llm_output_tokens,
                stream_options={"include_usage": True},
            )
        path = "/api/chat" if local else "/chat/completions"
        finished = False
        try:
            async with self.client.stream(
                "POST",
                settings.llm_url.rstrip("/") + path,
                json=payload,
                headers=headers,
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if len(line) > 65536:
                        raise GenerationError("response_limit")
                    if not line or (not local and not line.startswith("data:")):
                        continue
                    if not local:
                        line = line[5:].strip()
                        if line == "[DONE]":
                            break
                    item = json.loads(line)
                    if item.get("error"):
                        raise GenerationError()
                    if local:
                        delta = item.get("message", {}).get("content", "")
                        if item.get("done"):
                            if item.get("done_reason") != "stop":
                                raise GenerationError("output_limit")
                            finished = True
                            result.usage = {
                                key: item[key]
                                for key in ("prompt_eval_count", "eval_count")
                                if type(item.get(key)) is int
                            }
                    else:
                        choices = item.get("choices", [])
                        delta = choices[0].get("delta", {}).get("content", "") if choices else ""
                        reason = choices[0].get("finish_reason") if choices else None
                        if reason:
                            if reason != "stop":
                                raise GenerationError("output_limit")
                            finished = True
                        usage = item.get("usage")
                        if isinstance(usage, dict):
                            result.usage = {
                                key: value
                                for key, value in usage.items()
                                if key in {"prompt_tokens", "completion_tokens", "total_tokens"}
                                and type(value) is int
                            }
                    if not isinstance(delta, str):
                        raise GenerationError()
                    result.text += delta
                    if len(result.text) > MAX_ANSWER_CHARS:
                        raise GenerationError("response_limit")
                    if delta:
                        yield delta
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise GenerationError() from exc
        if not finished or not result.text.strip():
            raise GenerationError("stream_interrupted")
