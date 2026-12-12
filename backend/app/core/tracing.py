"""OpenTelemetry spans across HTTP, Agent runs and RabbitMQ deliveries."""

import asyncio
from contextlib import contextmanager
from functools import wraps

from opentelemetry import trace
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from app.core.config import settings

_propagator = TraceContextTextMapPropagator()
_provider = None
_tracer = None


def start_tracing(service_name):
    global _provider, _tracer
    if not settings.TRACE_OTLP_ENDPOINT or _provider is not None:
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.sdk.trace.sampling import TraceIdRatioBased

    _provider = TracerProvider(
        resource=Resource.create({"service.name": service_name}),
        sampler=TraceIdRatioBased(settings.TRACE_SAMPLE_RATE),
    )
    _provider.add_span_processor(BatchSpanProcessor(
        OTLPSpanExporter(endpoint=settings.TRACE_OTLP_ENDPOINT, timeout=2),
        max_queue_size=512,
    ))
    _tracer = _provider.get_tracer("meetingmind")


def stop_tracing():
    global _provider, _tracer
    if _provider is not None:
        _provider.shutdown()
        _provider = _tracer = None


def inject(headers):
    if _tracer is not None:
        _propagator.inject(headers)
    return headers


def link(carrier):
    context = trace.get_current_span(_propagator.extract(carrier or {})).get_span_context()
    if context.is_valid:
        trace.get_current_span().add_link(context)


@contextmanager
def span(name, *, carrier=None, kind=trace.SpanKind.INTERNAL, attributes=None):
    if _tracer is None:
        yield trace.INVALID_SPAN
        return
    context = _propagator.extract(carrier) if carrier is not None else None
    with _tracer.start_as_current_span(
        name, context=context, kind=kind, attributes=attributes,
        record_exception=False, set_status_on_exception=False,
    ) as active:
        try:
            yield active
        except asyncio.CancelledError:
            active.set_attribute("meetingmind.cancelled", True)
            raise
        except Exception as error:
            active.set_attribute("error.type", type(error).__name__)
            active.set_status(trace.StatusCode.ERROR)
            raise


def traced(name):
    def decorate(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            with span(name):
                return await func(*args, **kwargs)
        return wrapper
    return decorate


def current_trace_id():
    context = trace.get_current_span().get_span_context()
    return f"{context.trace_id:032x}" if context.is_valid else None


def annotate(**attributes):
    active = trace.get_current_span()
    for name, value in attributes.items():
        if value is not None:
            active.set_attribute(name, value)


class TraceMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if _tracer is None or scope["type"] != "http" or not scope["path"].startswith("/api/v1/"):
            await self.app(scope, receive, send)
            return
        if scope["path"] == "/api/v1/telemetry/browser":
            await self.app(scope, receive, send)
            return

        carrier = {
            key.decode("ascii"): value.decode("latin-1")
            for key, value in scope["headers"] if key == b"traceparent"
        }
        method = scope["method"]
        with span(method, carrier=carrier, kind=trace.SpanKind.SERVER) as active:
            async def send_event(message):
                if message["type"] == "http.response.start":
                    status = message["status"]
                    active.set_attribute("http.response.status_code", status)
                    if status >= 500:
                        active.set_status(trace.StatusCode.ERROR)
                    for key, value in message.get("headers", []):
                        if key.lower() == b"x-request-id":
                            active.set_attribute("meetingmind.request_id", value.decode("ascii"))
                    context = active.get_span_context()
                    if context.is_valid:
                        message["headers"] = [
                            *message.get("headers", []),
                            (b"x-trace-id", f"{context.trace_id:032x}".encode()),
                            (b"x-trace-sampled", b"1" if context.trace_flags.sampled and settings.TRACE_BROWSER_ENABLED else b"0"),
                        ]
                await send(message)

            async def receive_event():
                message = await receive()
                if message["type"] == "http.disconnect":
                    active.set_attribute("meetingmind.disconnected", True)
                return message

            try:
                await self.app(scope, receive_event, send_event)
            finally:
                route = getattr(scope.get("route"), "path", None)
                if route:
                    active.update_name(f"{method} {route}")
                    active.set_attribute("http.route", route)
