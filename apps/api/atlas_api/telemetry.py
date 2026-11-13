"""Allowlisted Atlas telemetry. No automatic framework or client instrumentation."""

import json
import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic
from urllib.parse import urlsplit
from uuid import UUID

from opentelemetry import metrics, trace
from opentelemetry.context import Context
from opentelemetry.trace import StatusCode

BUCKETS = (0.005, 0.025, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600)
_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
_service = "atlas-api"
_tracer = trace.get_tracer("atlas")
_meter = metrics.get_meter("atlas")
_log = logging.getLogger("atlas.telemetry")
_providers = None


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # Library messages, formatted arguments and exception payloads can contain private data.
        fields = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "service": _service,
            "event": getattr(record, "atlas_event", "process_log"),
        }
        if request_id := _request_id.get():
            fields["request_id"] = request_id
        context = trace.get_current_span().get_span_context()
        if context.is_valid:
            fields.update(trace_id=f"{context.trace_id:032x}", span_id=f"{context.span_id:016x}")
        fields.update(getattr(record, "atlas_fields", {}))
        return json.dumps(fields)


def configure_logs(service: str) -> None:
    global _service
    _service = service
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    # Uvicorn installs its own handlers before importing the application.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
    logging.getLogger("uvicorn.access").disabled = True
    for name in ("httpx", "httpcore", "rq", "opentelemetry"):
        logging.getLogger(name).setLevel(logging.WARNING)


def start_export(*, forked_job: bool = False) -> None:
    global _providers, _tracer, _meter
    endpoint = os.getenv("ATLAS_TELEMETRY_ENDPOINT", "").rstrip("/")
    if not endpoint or _providers is not None:
        return

    try:
        url = urlsplit(endpoint)
        valid = url.scheme in {"http", "https"} and url.hostname and not (
            url.username or url.password or url.query or url.fragment
        )
    except ValueError:
        valid = False
    if not valid:
        emit("telemetry.invalid_endpoint", outcome="failure")
        return

    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.metrics import Counter, Histogram, MeterProvider
    from opentelemetry.sdk.metrics.export import (
        AggregationTemporality,
        PeriodicExportingMetricReader,
    )
    from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.sdk.trace.sampling import ALWAYS_ON
    from requests import Session

    def export_session() -> Session:
        session = Session()
        session.trust_env = False
        return session

    resource = Resource({"service.name": _service, "service.instance.id": _service})
    traces = TracerProvider(resource=resource, sampler=ALWAYS_ON, shutdown_on_exit=False)
    traces.add_span_processor(BatchSpanProcessor(
        OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces", timeout=1, session=export_session()),
        max_queue_size=512, max_export_batch_size=128, schedule_delay_millis=500,
    ))
    reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(
            endpoint=f"{endpoint}/v1/metrics", timeout=1, session=export_session(),
            preferred_temporality={
                Counter: AggregationTemporality.DELTA,
                Histogram: AggregationTemporality.DELTA,
            } if forked_job else None,
        ),
        export_interval_millis=float("inf") if forked_job else 5000,
        export_timeout_millis=1000,
    )
    meters = MeterProvider(
        resource=resource, metric_readers=[reader], shutdown_on_exit=False,
        views=[View(
            instrument_type=Histogram,
            aggregation=ExplicitBucketHistogramAggregation(BUCKETS),
        )],
    )
    _providers = (meters, traces, forked_job)
    _tracer = traces.get_tracer("atlas")
    _meter = meters.get_meter("atlas")


def stop_export() -> None:
    """RQ exits its child with os._exit, so flush explicitly with a wall-clock cap."""
    global _providers, _tracer, _meter
    if _providers is None:
        return
    from threading import Thread

    meters, traces, forked_job = _providers
    _providers = None
    _tracer = trace.get_tracer("atlas")
    _meter = metrics.get_meter("atlas")

    def shutdown() -> None:
        if forked_job:
            meters.force_flush(timeout_millis=1000)
        meters.shutdown(timeout_millis=1200)
        traces.shutdown()

    thread = Thread(target=shutdown, daemon=True)
    thread.start()
    thread.join(timeout=2.5)


def emit(
    event: str, *, outcome: str | None = None, operation_id: UUID | None = None,
    generation: int | None = None, attempt: int | None = None,
    category: str | None = None, **dimensions: str,
) -> None:
    fields = dict(dimensions)
    if outcome is not None:
        fields["outcome"] = outcome
    if operation_id is not None:
        fields["operation_id"] = str(operation_id)
    if generation is not None:
        fields["generation"] = generation
    if attempt is not None:
        fields["attempt"] = attempt
    if category is not None:
        fields["category"] = category
    message = f"{event} category={category}" if category else event
    level = logging.WARNING if outcome in {"failure", "fallback"} else logging.INFO
    _log.log(level, message, extra={"atlas_event": event, "atlas_fields": fields})


def count(name: str, **labels: str) -> None:
    _meter.create_counter(name).add(1, labels)


def duration(name: str, seconds: float, **labels: str) -> None:
    if seconds >= 0:
        _meter.create_histogram(name, unit="s").record(seconds, labels)


@dataclass
class Operation:
    outcome: str = "success"
    category: str | None = None


@contextmanager
def operation(
    name: str, *, operation_id: UUID | None = None, generation: int | None = None,
) -> Iterator[Operation]:
    started = monotonic()
    result = Operation()
    with _tracer.start_as_current_span(
        name, record_exception=False, set_status_on_exception=False,
    ) as span:
        if operation_id is not None:
            span.set_attribute("atlas.operation_id", str(operation_id))
        if generation is not None:
            span.set_attribute("atlas.generation", generation)
        try:
            yield result
        except Exception:
            result.outcome = "failure"
            raise
        except BaseException:
            result.outcome = "cancelled"
            raise
        finally:
            if result.outcome == "failure":
                span.set_status(StatusCode.ERROR)
            span.set_attribute("atlas.outcome", result.outcome)
            if result.category:
                span.set_attribute("atlas.category", result.category)
            count("atlas_operations", operation=name, outcome=result.outcome)
            duration("atlas_operation_duration", monotonic() - started,
                     operation=name, outcome=result.outcome)
            emit(name, outcome=result.outcome, operation_id=operation_id, generation=generation,
                 category=result.category)


@contextmanager
def http_request(request_id: str) -> Iterator[trace.Span]:
    token = _request_id.set(request_id)
    try:
        with _tracer.start_as_current_span(
            "http.request", kind=trace.SpanKind.SERVER, context=Context(),
            record_exception=False, set_status_on_exception=False,
        ) as span:
            span.set_attribute("atlas.request_id", request_id)
            yield span
    finally:
        _request_id.reset(token)


def http_response(span: trace.Span, method: str, route: str, status: int, elapsed: float) -> None:
    method = method if method in {"GET", "POST", "PATCH", "DELETE", "HEAD", "OPTIONS"} else "OTHER"
    status_class = f"{status // 100}xx" if 100 <= status <= 599 else "other"
    labels = {"method": method, "route": route, "status_class": status_class}
    for key, value in labels.items():
        span.set_attribute(f"atlas.http.{key}", value)
    if status >= 500:
        span.set_status(StatusCode.ERROR)
    count("atlas_http_requests", **labels)
    duration("atlas_http_response_start", elapsed, **labels)
    emit("http.response_start", **labels)


def provider_tokens(usage: dict[str, int], provider: str) -> None:
    pairs = (("prompt_eval_count", "eval_count") if provider == "ollama"
             else ("prompt_tokens", "completion_tokens"))
    for key, direction in zip(pairs, ("input", "output"), strict=True):
        if key in usage and usage[key] >= 0:
            _meter.create_counter("atlas_provider_tokens").add(
                usage[key], {"provider": provider, "direction": direction},
            )
