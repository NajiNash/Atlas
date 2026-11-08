"""Explicit CI-only provider double. Production configuration cannot select it."""

import asyncio
import json

from atlas_api.llm_provider import GenerationError
from atlas_api.main import create_app


class ContractProvider:
    def identity(self):
        return {
            "provider": "fixture",
            "model": "CI contract fixture",
            "context_tokens": 8192,
            "output_tokens": 640,
        }

    async def check(self):
        return None

    async def stream(self, messages, result, *, schema=None):
        payload = json.loads(messages[-1]["content"])
        question = payload.get("question", "")
        if "model failure" in question.lower():
            raise GenerationError()
        text = payload["EVIDENCE"][0]["excerpt"]
        answer = f"The source describes this point. {text[:240]} [S1]"
        if "DRAFT" in payload:
            answer = json.dumps(
                {
                    "audit_findings": [],
                    "insufficient_evidence": False,
                    "statements": [{"text": answer.removesuffix(" [S1]"), "citations": ["S1"]}],
                }
            )
        for offset in range(0, len(answer), 12):
            part = answer[offset : offset + 12]
            result.text += part
            yield part
            await asyncio.sleep(0.3 if "slow" in question.lower() else 0.02)


app = create_app()
app.state.llm = ContractProvider()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
