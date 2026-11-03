from functools import lru_cache
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_prefix="ATLAS_")
    environment: str = "development"
    database_url: str = "postgresql+psycopg://atlas:atlas_local@127.0.0.1:5432/atlas"
    cors_origins: list[str] = ["http://localhost:3000"]
    session_hours: int = Field(default=168, ge=1, le=720)
    cookie_secure: bool = False

    @property
    def cookie_name(self) -> str:
        return "__Host-atlas_session" if self.cookie_secure else "atlas_session"

    @model_validator(mode="after")
    def secure_production(self) -> "Settings":
        if self.environment not in {"development", "test", "production"}:
            raise ValueError("Unknown environment")
        if self.environment == "production" and (
            not self.cookie_secure or any(not x.startswith("https://") for x in self.cors_origins)
        ):
            raise ValueError("Production requires Secure cookies and HTTPS origins")
        return self

    @field_validator("database_url")
    @classmethod
    def require_postgres(cls, value: str) -> str:
        if not value.startswith("postgresql+psycopg://"):
            raise ValueError("Use a postgresql+psycopg database URL")
        return value

    @field_validator("cors_origins")
    @classmethod
    def explicit_origins(cls, value: list[str]) -> list[str]:
        if not value or any(
            urlsplit(origin).scheme not in {"http", "https"}
            or not urlsplit(origin).netloc
            or urlsplit(origin).path
            or urlsplit(origin).query
            or urlsplit(origin).fragment
            or urlsplit(origin).username
            for origin in value
        ):
            raise ValueError("CORS requires explicit origins")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
