from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase

from atlas_api.config import Settings


class Base(DeclarativeBase):
    """Future domain models register metadata here; no speculative tables."""


def make_engine(settings: Settings):
    return create_engine(
        settings.database_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3},
    )
