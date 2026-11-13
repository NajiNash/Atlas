"""Streaming adapters with bounded inputs, private credentials, and safe errors."""

import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from atlas_api.config import Settings
from atlas_api.telemetry import operation, provider_tokens

QWEN_DIGEST = "sha256:d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04"
MAX_ANSWER_CHARS = 10000


class GenerationError(Exception):
    def __init__(self, code: str = "model_unavailable") -> None:
        self.code = code
        super().__init__(code)


@dataclass
class Generation:
    text: str = ""
    usage: dict[str, int] = field(default_factory=dict)


async def bounded_lines(response: httpx.Response) -> AsyncIterator[str]:
    buffer = b""
    total = 0
    async for block in response.aiter_bytes(chunk_size=4096):
        total += len(block)
        if total > 512 * 1024:
            raise GenerationError("response_limit")
        buffer += block
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            if len(line) > 65536:
                raise GenerationError("response_limit")
            yield line.decode("utf-8").rstrip("\r")
        if len(buffer) > 65536:
            raise GenerationError("response_limit")
    if buffer:
        yield buffer.decode("utf-8").rstrip("\r")


class LLMProvider(Protocol):
    def identity(self) -> dict[str, str | int]: ...
    async def check(self) -> None: ...
    def stream(
        self,
        messages: list[dict[str, str]],
        result: Generation,
        *,
        schema: dict | None = None,
        output_tokens: int | None = None,
    ) -> AsyncIterator[str]: ...


def token_bound(messages: list[dict[str, str]]) -> int:
    """UTF-8 bytes bound BPE text tokens conservatively, plus template overhead."""
    return sum(len(message["content"].encode("utf-8")) + 128 for message in messages) + 128


class HTTPProvider:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self.client = client or httpx.AsyncClient(
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(settings.llm_timeout_seconds, connect=3),
            limits=httpx.Limits(max_connections=2),
        )

    def identity(self) -> dict[str, str | int]:
        return {
            "provider": self.settings.llm_provider,
            "model": self.settings.llm_model,
            "revision": (
                self.settings.llm_digest
                or (
                    QWEN_DIGEST
                    if self.settings.llm_model == "qwen3.5:4b-q4_K_M"
                    else "unconfigured"
                )
            )
            if self.settings.llm_provider == "ollama"
            else self.settings.llm_model,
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
            if not expected and self.settings.llm_model == "qwen3.5:4b-q4_K_M":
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
        self,
        messages: list[dict[str, str]],
        result: Generation,
        *,
        schema: dict | None = None,
        output_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        with operation("model_generation"):
            async with aclosing(self._stream(
                messages, result, schema=schema, output_tokens=output_tokens,
            )) as upstream:
                async for delta in upstream:
                    yield delta
            provider_tokens(result.usage, self.settings.llm_provider)

    async def _stream(
        self,
        messages: list[dict[str, str]],
        result: Generation,
        *,
        schema: dict | None = None,
        output_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        settings = self.settings
        budget = settings.llm_output_tokens if output_tokens is None else output_tokens
        if not 1 <= budget <= settings.llm_output_tokens:
            raise GenerationError("output_limit")
        if token_bound(messages) + budget > settings.llm_context_tokens:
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
            if settings.llm_model == "qwen3:4b":
                payload["think"] = True
            elif settings.llm_model.startswith("qwen3.5:"):
                payload["think"] = False
            payload.update(
                keep_alive="30m",
                options={
                    "temperature": settings.llm_temperature,
                    "num_ctx": settings.llm_context_tokens,
                    "num_predict": budget,
                    "num_thread": 4,
                    "seed": 17,
                    "repeat_penalty": 1.1,
                },
            )
            if settings.llm_model.startswith("qwen3.5:"):
                # The artifact's presence penalty discourages repeating evidence terminology.
                payload["options"].update(presence_penalty=0, repeat_penalty=1.0)
        else:
            payload.update(
                temperature=settings.llm_temperature,
                max_tokens=budget,
                stream_options={"include_usage": True},
            )
        if schema is not None:
            if local:
                payload["format"] = schema
                payload["options"].update(temperature=0, repeat_penalty=1.0)
            else:
                payload["temperature"] = 0
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "atlas_evidence_edit",
                        "strict": True,
                        "schema": schema,
                    },
                }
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
                async for line in bounded_lines(response):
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
