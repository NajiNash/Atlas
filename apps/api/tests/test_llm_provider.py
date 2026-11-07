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


def test_local_model_identity_stream_controls_and_usage():
    async def run():
        seen = []

        def respond(request):
            if request.url.path == "/api/tags":
                return httpx.Response(
                    200, json={"models": [{"name": "qwen3:4b", "digest": QWEN_DIGEST}]}
                )
            seen.append(json.loads(request.content))
            body = [
                {"message": {"content": "Hello "}, "done": False},
                {"message": {"content": "[S1]"}, "done": False},
                {"done": True, "done_reason": "stop", "eval_count": 2},
            ]
            return httpx.Response(200, text="\n".join(map(json.dumps, body)))

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            provider = HTTPProvider(Settings(_env_file=None), client)
            await provider.check()
            result = Generation()
            pieces = [
                piece
                async for piece in provider.stream(
                    [{"role": "user", "content": "Question"}], result
                )
            ]
        assert pieces == ["Hello ", "[S1]"] and result.text == "Hello [S1]"
        assert result.usage == {"eval_count": 2}
        assert seen[0]["think"] is False and "tools" not in seen[0]
        assert seen[0]["options"]["num_ctx"] == 8192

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
