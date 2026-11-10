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

    async def stream(self, messages, result, *, schema=None, output_tokens=None):
        payload = json.loads(messages[-1]["content"])
        question = payload.get("question", "")
        if "invalid quotation" in question.lower():
            await asyncio.sleep(0.75)
            result.text = json.dumps({"quote_id": "Q999", "meaning": "A bad upstream result.",
                                      "implication": "This could mislead."})
            yield result.text
            return
        if "model failure" in question.lower():
            raise GenerationError()
        text = payload["EVIDENCE"][0]["excerpt"]
        sentence = text.split(". ")[0].rstrip(".")
        answer = f"The source describes this point [S1]. {sentence} [S1]."
        if payload.get("coverage") == "sampled excerpts":
            quote_id = next(iter(payload["QUOTATIONS"]), "")
            answer = json.dumps({
                "quote_id": quote_id,
                "meaning": "This is a source fact.",
                "implication": "This could help a reader inspect the cited passage.",
            })
        elif schema is not None and "evidence_ids" in schema.get("properties", {}):
            answer = json.dumps(
                {
                    "evidence_ids": [item["id"] for item in payload["EVIDENCE"]],
                }
            )
        else:
            answer = json.dumps({"sentences": [
                {"text": "The source describes this point.", "evidence_ids": ["S1"]},
                {"text": sentence + ".", "evidence_ids": ["S1"]},
            ]})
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
