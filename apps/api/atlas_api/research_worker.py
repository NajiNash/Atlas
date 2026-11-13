"""Dedicated durable worker. PostgreSQL claims and recovers pending runs."""

import logging

import anyio

from atlas_api.config import get_settings
from atlas_api.database import make_engine
from atlas_api.embedding_provider import HttpEmbeddingProvider
from atlas_api.llm_provider import HTTPProvider
from atlas_api.rerank_provider import HttpReranker, ThreadReranker
from atlas_api.research_store import claim_next
from atlas_api.research_workflow import process_run
from atlas_api.telemetry import configure_logs, start_export, stop_export

logger = logging.getLogger("atlas.research")


async def work() -> None:
    start_export()
    settings = get_settings()
    engine = make_engine(settings)
    llm = HTTPProvider(settings)
    embedding = HttpEmbeddingProvider(settings.embedding_url)
    reranker = ThreadReranker(HttpReranker(settings.rerank_url))
    try:
        while True:
            try:
                run_id = claim_next(engine, llm.identity())
                if run_id is not None:
                    await process_run(engine, run_id, settings, llm, embedding, reranker)
            except Exception:
                logger.error("research_worker_cycle_failed")
            await anyio.sleep(1)
    finally:
        await llm.client.aclose()
        engine.dispose()
        stop_export()


if __name__ == "__main__":
    configure_logs("atlas-research-worker")
    anyio.run(work)
