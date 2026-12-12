"""Bounded same-origin ingestion for browser spans."""

import time
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import settings
from app.core.rate_limiter import user_rate_limit

router = APIRouter()


class BrowserSpan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    span_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    operation: Literal["browser.http", "browser.sse", "browser.meeting.create", "browser.tool.confirm"]
    outcome: Literal["completed", "failed", "cancelled"]
    started_ms: int = Field(gt=0, lt=10**14)
    duration_ms: int = Field(ge=0, le=600_000)
    first_event_ms: int | None = Field(default=None, ge=0, le=600_000)
    status: int | None = Field(default=None, ge=100, le=599)


@router.post("/browser", status_code=204, include_in_schema=False)
async def browser_span(
    data: BrowserSpan,
    _limit: None = Depends(user_rate_limit("browser_trace", 120, 60)),
):
    if not settings.TRACE_BROWSER_ENABLED or not settings.TRACE_OTLP_ENDPOINT:
        return Response(status_code=404)
    if abs(int(time.time() * 1000) - data.started_ms) > 900_000 or not (
        int(data.trace_id, 16) and int(data.span_id, 16)
    ):
        return Response(status_code=422)

    attributes = [{"key": "meetingmind.outcome", "value": {"stringValue": data.outcome}}]
    for key, value in (("http.response.status_code", data.status),
                       ("meetingmind.first_event_ms", data.first_event_ms)):
        if value is not None:
            attributes.append({"key": key, "value": {"intValue": str(value)}})
    payload = {"resourceSpans": [{
        "resource": {"attributes": [
            {"key": "service.name", "value": {"stringValue": "meetingmind-browser"}},
        ]},
        "scopeSpans": [{"scope": {"name": "meetingmind.browser"}, "spans": [{
            "traceId": data.trace_id, "spanId": data.span_id, "name": data.operation,
            "kind": 3,
            "startTimeUnixNano": str(data.started_ms * 1_000_000),
            "endTimeUnixNano": str((data.started_ms + data.duration_ms) * 1_000_000),
            "attributes": attributes,
            "status": {"code": 2 if data.outcome == "failed" else 0},
        }]}],
    }]}
    try:
        async with httpx.AsyncClient(timeout=2, trust_env=False) as client:
            result = await client.post(settings.TRACE_OTLP_ENDPOINT, json=payload)
        return Response(status_code=204 if result.is_success else 503)
    except httpx.HTTPError:
        return Response(status_code=503)
