import logging
from contextlib import asynccontextmanager
from threading import BoundedSemaphore
from uuid import uuid4

import anyio
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from atlas_api.chat_routes import router as chat_router
from atlas_api.config import Settings, get_settings
from atlas_api.database import make_engine
from atlas_api.embedding_provider import HttpEmbeddingProvider
from atlas_api.ingestion_queue import queue
from atlas_api.llm_provider import HTTPProvider
from atlas_api.rerank_provider import HttpReranker, ThreadReranker
from atlas_api.research_routes import router as research_router
from atlas_api.routes import router
from atlas_api.search_routes import router as search_router
from atlas_api.source_routes import UPLOAD_PATH
from atlas_api.source_routes import router as source_router

logger = logging.getLogger("atlas.api")


class Health(BaseModel):
    status: str
    service: str = "atlas-api"


class Readiness(Health):
    database: str


def error_response(status: int, code: str, message: str, request: Request):
    return JSONResponse(
        status_code=status,
        content={
            "error": {"code": code, "message": message, "request_id": request.state.request_id}
        },
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    engine = make_engine(settings)
    delivery = queue(settings)
    llm = HTTPProvider(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        delivery.connection.close()
        await llm.client.aclose()
        engine.dispose()

    app = FastAPI(title="Atlas API", version="0.6.0", lifespan=lifespan)
    app.state.engine = engine
    app.state.settings = settings
    app.state.source_queue = delivery
    app.state.upload_slots = anyio.CapacityLimiter(settings.max_concurrent_uploads)
    app.state.embedding_provider = HttpEmbeddingProvider(settings.embedding_url)
    app.state.reranker = ThreadReranker(HttpReranker(settings.rerank_url))
    app.state.search_slots = BoundedSemaphore(2)
    app.state.llm = llm
    app.include_router(router)
    app.include_router(source_router)
    app.include_router(search_router)
    app.include_router(chat_router)
    app.include_router(research_router)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET"],
        allow_headers=["Content-Type"],
        expose_headers=["X-Request-ID"],
    )

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        request.state.request_id = str(uuid4())
        try:
            upload = request.method == "POST" and UPLOAD_PATH.fullmatch(request.url.path)
            media_type = "multipart/form-data" if upload else "application/json"
            if request.method not in {"GET", "HEAD", "OPTIONS"} and (
                request.headers.get("origin") not in settings.cors_origins
                or request.headers.get("x-atlas-csrf") != "1"
                or request.headers.get("content-type", "").split(";")[0] != media_type
            ):
                response = error_response(403, "csrf_rejected", "Request origin rejected", request)
            else:
                response = await call_next(request)
        except Exception:
            logger.error("Unhandled request error: %s", request.state.request_id)
            response = error_response(
                500, "internal_error", "An unexpected error occurred", request
            )
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return error_response(exc.status_code, "http_error", str(exc.detail), request)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return error_response(422, "validation_error", "Invalid request parameters", request)

    @app.get("/health", response_model=Health)
    def health():
        return Health(status="ok")

    @app.get(
        "/ready",
        response_model=Readiness,
        responses={503: {"description": "Dependency unavailable"}},
    )
    def ready(request: Request):
        try:
            with app.state.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except SQLAlchemyError:
            logger.warning("Database readiness failed: %s", request.state.request_id)
            return error_response(503, "database_unavailable", "Database is not ready", request)
        return Readiness(status="ready", database="connected")

    return app


app = create_app()
