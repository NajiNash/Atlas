from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_prefix="ATLAS_",
                                          hide_input_in_errors=True)
    environment: str = "development"
    database_url: str = "postgresql+psycopg://atlas:atlas_local@127.0.0.1:5432/atlas"
    cors_origins: list[str] = ["http://localhost:3000"]
    session_hours: int = Field(default=168, ge=1, le=720)
    cookie_secure: bool = False
    redis_url: str = "redis://127.0.0.1:6379/0"
    embedding_url: str = ""
    rerank_url: str = ""
    llm_provider: str = "ollama"
    llm_url: str = "http://ollama:11434"
    llm_model: str = "qwen3.5:4b-q4_K_M"
    llm_digest: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_temperature: float = Field(default=0.1, ge=0, le=1)
    llm_output_tokens: int = Field(default=640, ge=128, le=1024)
    llm_context_tokens: int = Field(default=8192, ge=4096, le=16384)
    llm_timeout_seconds: int = Field(default=150, ge=10, le=180)
    research_subquestions: int = Field(default=3, ge=1, le=3)
    research_search_calls: int = Field(default=4, ge=1, le=4)
    research_results_per_call: int = Field(default=5, ge=1, le=5)
    research_context_bytes: int = Field(default=3900, ge=500, le=6500)
    research_output_tokens: int = Field(default=640, ge=128, le=1024)
    research_deadline_seconds: int = Field(default=420, ge=30, le=900)
    research_queue_limit: int = Field(default=8, ge=1, le=24)
    source_storage: Path = Path(".atlas-storage")
    pdf_max_bytes: int = Field(default=20 * 1024**2, ge=1024, le=20 * 1024**2)
    pdf_max_pages: int = Field(default=200, ge=1, le=200)
    html_max_bytes: int = Field(default=5 * 1024**2, ge=1024, le=5 * 1024**2)
    url_max_redirects: int = Field(default=5, ge=0, le=5)
    url_timeout_seconds: int = Field(default=30, ge=1, le=30)
    extracted_max_chars: int = Field(default=2_000_000, ge=100, le=2_000_000)
    chunk_chars: int = Field(default=1200, ge=200, le=4000)
    chunk_overlap: int = Field(default=150, ge=0, le=500)
    job_timeout_seconds: int = Field(default=180, ge=5, le=300)
    recovery_interval_seconds: int = Field(default=5, ge=1, le=60)
    max_concurrent_uploads: int = Field(default=4, ge=1, le=12)
    max_processing_jobs: int = Field(default=1, ge=1, le=8)
    max_pending_sources: int = Field(default=10, ge=1, le=50)
    max_workspace_sources: int = Field(default=100, ge=1, le=500)
    max_source_attempts: int = Field(default=5, ge=1, le=10)
    orphan_retention_seconds: int = Field(default=3600, ge=120, le=86400)

    @model_validator(mode="after")
    def ingestion_settings(self) -> "Settings":
        if self.chunk_overlap >= self.chunk_chars // 2:
            raise ValueError("Chunk overlap must be less than half the chunk size")
        redis = urlsplit(self.redis_url)
        if redis.scheme not in {"redis", "rediss"} or not redis.hostname:
            raise ValueError("Use a Redis connection URL")
        return self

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
        if self.environment == "production":
            try:
                password = make_url(self.database_url).password
            except (ArgumentError, ValueError):
                raise ValueError("Production requires a valid PostgreSQL URL") from None
            if not password or password == "atlas_local":
                raise ValueError("Production requires a PostgreSQL password other than atlas_local")
        return self

    @field_validator("database_url")
    @classmethod
    def require_postgres(cls, value: str) -> str:
        if not value.startswith("postgresql+psycopg://"):
            raise ValueError("Use a postgresql+psycopg database URL")
        return value

    @field_validator("embedding_url")
    @classmethod
    def local_inference(cls, value: str) -> str:
        value = value.rstrip("/")
        if value not in {"", "http://embedding:8001", "http://127.0.0.1:8001"}:
            raise ValueError("Use the private Atlas embedding service")
        return value

    @field_validator("rerank_url")
    @classmethod
    def private_reranker(cls, value: str) -> str:
        value = value.rstrip('/')
        if value not in {'', 'http://reranker:8002', 'http://127.0.0.1:8002'}:
            raise ValueError('Use the private Atlas reranker service')
        return value

    @model_validator(mode="after")
    def generation_settings(self) -> "Settings":
        url = urlsplit(self.llm_url)
        if url.username or url.password or url.query or url.fragment:
            raise ValueError("Use a provider base URL without credentials")
        if self.llm_provider == "ollama":
            if self.llm_url not in {"http://ollama:11434", "http://127.0.0.1:11434"}:
                raise ValueError("Ollama must use the private local runtime")
        elif self.llm_provider == "hosted":
            if url.scheme != "https" or not url.hostname or not self.llm_api_key.get_secret_value():
                raise ValueError("Hosted inference requires HTTPS and a server-side API key")
        else:
            raise ValueError("Unknown LLM provider")
        return self

    @field_validator("cors_origins")
    @classmethod
    def explicit_origins(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("CORS requires explicit origins")
        for origin in value:
            try:
                url = urlsplit(origin)
                valid = (
                    url.scheme in {"http", "https"}
                    and bool(url.hostname)
                    and url.username is None
                    and url.port != 0
                    and origin == f"{url.scheme}://{url.netloc}"
                    and not any(char.isspace() or char in "*\\%" for char in origin)
                    and not url.netloc.endswith(":")
                )
            except ValueError:
                valid = False
            if not valid:
                raise ValueError("CORS requires explicit HTTP or HTTPS origins with valid ports")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
