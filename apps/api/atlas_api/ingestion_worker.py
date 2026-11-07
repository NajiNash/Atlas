"""Dedicated Linux RQ process with JSON job arguments."""

import argparse
import logging

from rq import Worker
from rq.serializers import JSONSerializer

from atlas_api.config import get_settings
from atlas_api.indexing import QUEUE_NAME as INDEX_QUEUE
from atlas_api.ingestion_queue import QUEUE_NAME, queue


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--queue", choices=[QUEUE_NAME, INDEX_QUEUE], default=QUEUE_NAME)
    delivery = queue(get_settings(), worker=True, name=parser.parse_args().queue)
    Worker([delivery], connection=delivery.connection, serializer=JSONSerializer).work(
        logging_level="WARNING"
    )


if __name__ == "__main__":
    main()
