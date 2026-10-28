from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_prefix="ATLAS_")
    environment: str = "development"
    database_url: str = "postgresql+psycopg://atlas:atlas_local@127.0.0.1:5432/atlas"
    cors_origins: list[str] = ["http://localhost:3000"]

    @field_validator("database_url")
    @classmethod
    def require_postgres(cls, value: str) -> str:
        if not value.startswith("postgresql+psycopg://"):
            raise ValueError("Use a postgresql+psycopg database URL")
        return value

    @field_validator("cors_origins")
    @classmethod
    def explicit_origins(cls, value: list[str]) -> list[str]:
        if not value or any(origin == "*" for origin in value):
            raise ValueError("CORS requires explicit origins")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
