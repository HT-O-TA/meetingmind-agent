from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.core import tracing
from app.core.rabbitmq import RabbitMQManager


@pytest.mark.asyncio
async def test_http_body_and_queue_context_share_one_trace(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(tracing, "_tracer", provider.get_tracer("test"))
    headers = {}
    with tracing.span("api"):
        with tracing.span("publish"):
            tracing.inject(headers)
    with tracing.span("consume", carrier=headers):
        with tracing.span("child"):
            pass
    publish, api, child, consume = exporter.get_finished_spans()
    assert {s.context.trace_id for s in (api, publish, child, consume)} == {api.context.trace_id}
    assert consume.parent.span_id == publish.context.span_id
    assert child.parent.span_id == consume.context.span_id


@pytest.mark.asyncio
async def test_browser_parent_reaches_publish_worker_and_retry(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(tracing, "_tracer", provider.get_tracer("test"))
    manager = RabbitMQManager()
    manager._get_publisher_channel = AsyncMock(return_value=None)
    manager._ensure_topology = AsyncMock()
    deliveries = []

    async def publish(channel, message, queue):
        deliveries.append(SimpleNamespace(body=message.body, headers=message.headers, ack=AsyncMock()))

    manager._confirmed_publish = publish
    app = FastAPI()
    app.add_middleware(tracing.TraceMiddleware)

    @app.post("/api/v1/meetings")
    async def create():
        await manager.publish_message("document_process", {"task_id": "test-id"})
        return {"ok": True}

    trace_id = "12345678901234567890123456789012"
    browser_span_id = "1234567890123456"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/v1/meetings", headers={
            "traceparent": f"00-{trace_id}-{browser_span_id}-01",
        })
    assert response.headers["x-trace-id"] == trace_id
    await manager._process_delivery(
        "document_process", deliveries[0], AsyncMock(side_effect=RuntimeError("private plaintext")), None,
    )
    await manager._process_delivery("document_process", deliveries[1], AsyncMock(), None)
    publish_span, api, retry, attempt1, attempt2 = exporter.get_finished_spans()
    assert api.name == "POST /api/v1/meetings"
    assert api.parent.span_id == int(browser_span_id, 16)
    assert publish_span.parent.span_id == api.context.span_id
    assert attempt1.parent.span_id == publish_span.context.span_id
    assert retry.parent.span_id == attempt1.context.span_id
    assert attempt2.parent.span_id == retry.context.span_id
    assert attempt2.attributes["meetingmind.attempt"] == 2
    assert attempt1.status.status_code.name == "ERROR"
    assert "private plaintext" not in str(attempt1.to_json())


def test_manual_action_links_prior_trace_without_reusing_it(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(tracing, "_tracer", provider.get_tracer("test"))
    with tracing.span("awaiting_confirmation"):
        origin = tracing.inject({})
    with tracing.span("confirm"):
        tracing.link(origin)
    first, second = exporter.get_finished_spans()
    assert second.context.trace_id != first.context.trace_id
    assert second.links[0].context.span_id == first.context.span_id
    assert second.links[0].context.trace_id == first.context.trace_id
