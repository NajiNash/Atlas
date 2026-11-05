"""Dedicated Linux RQ process with JSON job arguments."""

import logging

from rq import Worker
from rq.serializers import JSONSerializer

from atlas_api.config import get_settings
from atlas_api.ingestion_queue import queue


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    delivery = queue(get_settings(), worker=True)
    Worker([delivery], connection=delivery.connection, serializer=JSONSerializer).work(
        logging_level="WARNING"
    )


if __name__ == "__main__":
    main()
