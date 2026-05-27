"""OpenTelemetry tracing and Sentry exception capture.

Call `init_observability()` once at process start (Modal cold-boot or `agent dev` startup).
Use `tracer.start_as_current_span(...)` and `capture_exception(...)` everywhere else.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import sentry_sdk
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from src.config import settings

logger = logging.getLogger("ai-receptionist")

_initialized = False
_tracer: trace.Tracer | None = None


def init_observability() -> None:
    """Idempotent init for Sentry + OpenTelemetry."""
    global _initialized, _tracer
    if _initialized:
        return

    # --- Sentry --------------------------------------------------------
    if settings.sentry_dsn:
        sentry_sdk.init(
            dsn=settings.sentry_dsn,
            environment=settings.modal_env,
            traces_sample_rate=0.1,
            send_default_pii=False,
        )
        logger.info("Sentry initialized (env=%s)", settings.modal_env)
    else:
        logger.info("SENTRY_DSN not set — Sentry disabled")

    # --- OpenTelemetry -------------------------------------------------
    resource = Resource.create(
        {
            "service.name": settings.otel_service_name,
            "service.version": "0.1.0",
            "deployment.environment": settings.modal_env,
        }
    )
    provider = TracerProvider(resource=resource)

    endpoint = settings.otel_exporter_otlp_endpoint or os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    if endpoint:
        try:
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
            logger.info("OTLP exporter wired to %s", endpoint)
        except Exception as exc:  # exporter import / connect failure must not kill the agent
            logger.warning("OTLP exporter init failed: %s", exc)

    trace.set_tracer_provider(provider)
    _tracer = trace.get_tracer(settings.otel_service_name)
    _initialized = True


def get_tracer() -> trace.Tracer:
    if _tracer is None:
        init_observability()
    assert _tracer is not None
    return _tracer


@contextmanager
def call_span(name: str, **attributes: Any) -> Iterator[trace.Span]:
    """Context manager that creates an OTel span and tags it with attributes."""
    tracer = get_tracer()
    with tracer.start_as_current_span(name) as span:
        for k, v in attributes.items():
            if v is not None:
                span.set_attribute(k, v)
        try:
            yield span
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(trace.Status(trace.StatusCode.ERROR, str(exc)))
            capture_exception(exc, **attributes)
            raise


def capture_exception(exc: BaseException, **context: Any) -> None:
    """Send to Sentry with structured context."""
    if not settings.sentry_dsn:
        logger.exception("Exception (Sentry disabled): %s", exc)
        return
    with sentry_sdk.push_scope() as scope:
        for k, v in context.items():
            scope.set_tag(k, str(v)) if isinstance(v, (str, int, float, bool)) else scope.set_extra(
                k, v
            )
        sentry_sdk.capture_exception(exc)


def log_tool_latency(tool_name: str, latency_ms: float, **context: Any) -> None:
    """Record tool-call latency on the current span if one exists, plus structured log."""
    span = trace.get_current_span()
    if span is not None and span.is_recording():
        span.set_attribute(f"tool.{tool_name}.latency_ms", latency_ms)
        for k, v in context.items():
            if v is not None:
                span.set_attribute(f"tool.{tool_name}.{k}", v)
    logger.info(
        "tool=%s latency_ms=%.1f %s",
        tool_name,
        latency_ms,
        " ".join(f"{k}={v}" for k, v in context.items()),
    )


class LatencyTimer:
    """Tiny helper for recording per-stage latencies (STT, LLM TTFT, TTS TTFA, tool calls)."""

    def __init__(self) -> None:
        self._start = time.monotonic()
        self.metrics: dict[str, float] = {}

    def mark(self, stage: str) -> float:
        elapsed_ms = (time.monotonic() - self._start) * 1000.0
        # store first-occurrence latency only (stages should be unique anyway)
        self.metrics.setdefault(stage, elapsed_ms)
        return elapsed_ms

    def reset(self) -> None:
        self._start = time.monotonic()


__all__ = [
    "LatencyTimer",
    "call_span",
    "capture_exception",
    "get_tracer",
    "init_observability",
    "log_tool_latency",
    "logger",
]
