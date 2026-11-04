"""Only integration tests run this worker with the controlled HTML fixture."""

import os
import time

from rq import Queue, Worker
from rq.serializers import JSONSerializer

from atlas_api import ingestion_jobs
from atlas_api.config import get_settings
from atlas_api.ingestion_queue import queue

FIXTURE_URL = "https://example.org/atlas-m03-fixture"
real_fetch = ingestion_jobs.fetch_html


def controlled_fetch(url, settings):
    if url == FIXTURE_URL:
        return (
            b"<title>Atlas Coastal Survey</title><nav>Menu</nav><main><h1>Field report</h1>"
            b"<p>Coastal survey records the northern shoreline.</p></main>",
            "https://example.org/atlas-m03-fixture/final",
            "text/html",
        )
    return real_fetch(url, settings)


def blocked_extract(*_):
    # The crash test kills this disposable process group after its lease commits.
    time.sleep(60)
    raise AssertionError("The crash test did not stop its worker")


def main() -> None:
    delivery = queue(get_settings(), worker=True)
    if name := os.environ.get("ATLAS_TEST_QUEUE"):
        delivery = Queue(name, connection=delivery.connection, serializer=JSONSerializer)
    ingestion_jobs.fetch_html = controlled_fetch
    if os.environ.get("ATLAS_TEST_BLOCK_EXTRACTION") == "1":
        ingestion_jobs.extract_pdf = blocked_extract
    Worker([delivery], connection=delivery.connection, serializer=JSONSerializer).work(
        logging_level="WARNING"
    )


if __name__ == "__main__":
    main()
