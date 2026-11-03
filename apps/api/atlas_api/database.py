from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase

from atlas_api.config import Settings


class Base(DeclarativeBase):
    """Domain metadata; Alembic owns schema creation and changes."""


def make_engine(settings: Settings):
    return create_engine(
        settings.database_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3},
    )
