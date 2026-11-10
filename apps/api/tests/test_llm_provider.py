import asyncio
import json

import httpx
import pytest

from atlas_api.config import Settings
from atlas_api.llm_provider import (
    QWEN_DIGEST,
    Generation,
    GenerationError,
    HTTPProvider,
    token_bound,
)


@pytest.mark.parametrize(
    "model,thinking",
    [("qwen2.5:7b-instruct", False), ("qwen3:4b", True), ("qwen3.5:4b-q4_K_M", False)],
)
def test_local_model_identity_stream_controls_and_usage(model, thinking):
    async def run():
        seen = []

        def respond(request):
            if request.url.path == "/api/tags":
                return httpx.Response(
                    200, json={"models": [{"name": model, "digest": QWEN_DIGEST}]}
                )
            seen.append(json.loads(request.content))
            body = [
                {
                    "message": {"thinking": "Private reasoning must never be emitted."},
                    "done": False,
                },
                {"message": {"content": "Hello "}, "done": False},
                {"message": {"content": "[S1]"}, "done": False},
                {"done": True, "done_reason": "stop", "eval_count": 2},
            ]
            return httpx.Response(200, text="\n".join(map(json.dumps, body)))

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            provider = HTTPProvider(
                Settings(_env_file=None, llm_model=model, llm_digest=QWEN_DIGEST), client
            )
            await provider.check()
            result = Generation()
            pieces = [
                piece
                async for piece in provider.stream(
                    [{"role": "user", "content": "Question"}],
                    result,
                    schema={"type": "object", "properties": {}},
                )
            ]
        assert pieces == ["Hello ", "[S1]"] and result.text == "Hello [S1]"
        assert result.usage == {"eval_count": 2}
        assert "tools" not in seen[0]
        assert seen[0].get("think", False) is thinking
        if model.startswith("qwen3.5:"):
            assert seen[0]["think"] is False
            assert seen[0]["options"]["presence_penalty"] == 0
        assert seen[0]["messages"][-1]["content"] == "Question"
        assert seen[0]["options"]["num_ctx"] == 8192
        assert seen[0]["format"] == {"type": "object", "properties": {}}
        assert seen[0]["options"]["temperature"] == 0
        assert seen[0]["options"]["repeat_penalty"] == 1.0

    asyncio.run(run())


@pytest.mark.parametrize(
    "payload,code",
    [
        ('{"message":{"content":"partial"}}', "stream_interrupted"),
        ('{"done":true,"done_reason":"length"}', "output_limit"),
        ('{"error":"private provider details"}', "model_unavailable"),
    ],
)
def test_provider_failure_is_safe(payload, code):
    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, text=payload))
        ) as client:
            provider = HTTPProvider(Settings(_env_file=None), client)
            with pytest.raises(GenerationError) as error:
                async for _ in provider.stream([{"role": "user", "content": "test"}], Generation()):
                    pass
            assert str(error.value) == code

    asyncio.run(run())


def test_token_bound_counts_unicode_bytes_and_hosted_requires_explicit_credentials():
    assert token_bound([{"role": "user", "content": "é"}]) == 258
    with pytest.raises(ValueError):
        Settings(_env_file=None, llm_provider="hosted", llm_url="https://models.example/v1")


def test_hosted_stream_is_explicit_and_never_sends_credentials_in_payload():
    async def run():
        seen = []

        def respond(request):
            seen.append(request)
            items = [
                {"choices": [{"delta": {"content": "Supported [S1]"}}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
                {"choices": [], "usage": {"total_tokens": 21, "private": 42}},
            ]
            return httpx.Response(
                200,
                text="\n\n".join("data: " + json.dumps(item) for item in items)
                + "\n\ndata: [DONE]\n\n",
            )

        settings = Settings(
            _env_file=None,
            llm_provider="hosted",
            llm_url="https://configured.example/v1",
            llm_model="configured-model",
            llm_api_key="test-only-key",
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            provider = HTTPProvider(settings, client)
            await provider.check()
            result = Generation()
            assert [
                part
                async for part in provider.stream(
                    [{"role": "user", "content": "untrusted text"}],
                    result,
                    schema={"type": "object", "properties": {}},
                )
            ] == ["Supported [S1]"]
        assert len(seen) == 1 and seen[0].url.host == "configured.example"
        assert seen[0].headers["Authorization"] == "Bearer test-only-key"
        assert json.loads(seen[0].content)["response_format"]["type"] == "json_schema"
        assert b"test-only-key" not in seen[0].content
        assert "test-only-key" not in str(provider.identity())
        assert result.usage == {"total_tokens": 21}

    asyncio.run(run())


def test_unexpected_model_artifact_is_rejected():
    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200, json={"models": [{"name": "qwen3.5:4b-q4_K_M", "digest": "unexpected"}]}
                )
            )
        ) as client:
            with pytest.raises(GenerationError, match="model_not_ready"):
                await HTTPProvider(Settings(_env_file=None), client).check()

    asyncio.run(run())


@pytest.mark.parametrize("model", [None, "custom-model:latest"])
def test_only_default_model_has_an_implicit_artifact_pin(model):
    async def run():
        settings = Settings(_env_file=None, **({"llm_model": model} if model else {}))
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _: httpx.Response(
                    200, json={"models": [{"name": settings.llm_model, "digest": QWEN_DIGEST}]}
                )
            )
        ) as client:
            provider = HTTPProvider(settings, client)
            if model:
                assert provider.identity()["revision"] == "unconfigured"
                with pytest.raises(GenerationError, match="model_not_ready"):
                    await provider.check()
            else:
                assert provider.identity()["revision"] == QWEN_DIGEST
                await provider.check()

    asyncio.run(run())


@pytest.mark.parametrize("local", [True, False])
def test_per_insight_output_budget_is_sent_to_the_configured_provider(local):
    async def run():
        seen = []

        def respond(request):
            seen.append(json.loads(request.content))
            body = (
                '{"message":{"content":"ok"},"done":true,"done_reason":"stop"}' if local else
                'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}'
            )
            return httpx.Response(200, text=body)

        settings = Settings(_env_file=None, **({} if local else {
            "llm_provider": "hosted", "llm_url": "https://configured.example/v1",
            "llm_model": "configured-model", "llm_api_key": "test-only-key",
        }))
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            provider = HTTPProvider(settings, client)
            async for _ in provider.stream([], Generation(), output_tokens=213):
                pass
            assert (seen[0]["options"]["num_predict"] if local else
                    seen[0]["max_tokens"]) == 213
            for invalid in (0, settings.llm_output_tokens + 1):
                with pytest.raises(GenerationError, match="output_limit"):
                    async for _ in provider.stream([], Generation(), output_tokens=invalid):
                        pass
            assert len(seen) == 1

    asyncio.run(run())
