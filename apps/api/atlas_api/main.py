from contextlib import asynccontextmanager
from threading import BoundedSemaphore
from time import monotonic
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
from starlette.types import ASGIApp, Message, Receive, Scope, Send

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
from atlas_api.telemetry import (
    configure_logs,
    count,
    duration,
    emit,
    http_request,
    http_response,
    start_export,
    stop_export,
)


class ObserveHTTP:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        started = monotonic()
        with http_request(request_id) as span:
            chat_started = None
            finished = disconnected = False

            async def observe_receive() -> Message:
                nonlocal disconnected
                message = await receive()
                if message["type"] == "http.disconnect" and not finished:
                    disconnected = True
                return message

            async def observe_send(message: Message) -> None:
                nonlocal chat_started, finished
                await send(message)
                if message["type"] == "http.response.start":
                    if state.get("chat_turn_id") and message["status"] == 200:
                        chat_started = monotonic()
                        emit("chat.response_start", operation_id=state["chat_turn_id"])
                    route = getattr(scope.get("route"), "path", None) or "unmatched"
                    http_response(span, scope["method"], route, message["status"],
                                  monotonic() - started)

                elif message["type"] == "http.response.body" and not message.get("more_body"):
                    finished = True

            try:
                await self.app(scope, observe_receive, observe_send)
            except OSError:
                disconnected = True
                raise
            finally:
                if chat_started is not None:
                    outcome = state.get("chat_outcome", "cancelled")
                    if disconnected or outcome == "disconnected":
                        outcome = "disconnected"
                    elif not finished and outcome == "success":
                        outcome = "cancelled"
                    count("atlas_chat_streams", outcome=outcome)
                    duration("atlas_chat_stream_duration", monotonic() - chat_started,
                             outcome=outcome)
                    emit("chat.stream_end", operation_id=state["chat_turn_id"], outcome=outcome)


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
        start_export()
        try:
            yield
        finally:
            delivery.connection.close()
            await llm.client.aclose()
            engine.dispose()
            stop_export()

    app = FastAPI(
        title="Atlas API", version="0.6.0", lifespan=lifespan,
        telemetry={"tracing": False, "metrics": False, "logs": False, "auto_configure": False},
    )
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
            emit("http.unhandled_error", outcome="failure")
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
            emit("database.readiness", outcome="failure")
            return error_response(503, "database_unavailable", "Database is not ready", request)
        return Readiness(status="ready", database="connected")

    app.add_middleware(ObserveHTTP)
    return app


configure_logs("atlas-api")
app = create_app()
