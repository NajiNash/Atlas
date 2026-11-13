"""Dedicated Linux RQ process with JSON job arguments."""

import argparse

from rq import Worker
from rq.serializers import JSONSerializer

from atlas_api.config import get_settings
from atlas_api.indexing import QUEUE_NAME as INDEX_QUEUE
from atlas_api.ingestion_queue import QUEUE_NAME, queue
from atlas_api.telemetry import configure_logs


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--queue", choices=[QUEUE_NAME, INDEX_QUEUE], default=QUEUE_NAME)
    name = parser.parse_args().queue
    configure_logs("atlas-indexer" if name == INDEX_QUEUE else "atlas-worker")
    delivery = queue(get_settings(), worker=True, name=name)
    Worker([delivery], connection=delivery.connection, serializer=JSONSerializer).work(
        logging_level="WARNING"
    )


if __name__ == "__main__":
    main()
