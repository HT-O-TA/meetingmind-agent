import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from openai import AsyncOpenAI, RateLimitError

from app.api.v1.endpoints import rag
from app.core.config import settings
from app.core.middleware import AgentConcurrencyMiddleware
from app.schemas.rag import RAGAskRequest
from app.services.llm_service import LLMService
from app.services.rag_service import RAGService
from app.services.token_budget_ledger import get_active_token_budget_ledger


def vector_fixture():
    return SimpleNamespace(search_with_multi_retrieval=AsyncMock(return_value=[
        {"chunk_id": 1, "chunk_text": "项目周五上线。"},
    ]))


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["invalid_json", "timeout", "rate_limit"])
async def test_rag_fallback_reuses_run_ledger(monkeypatch, failure):
    monkeypatch.setattr(settings, "RAG_FALLBACK_MODEL", "backup-fixture")
    monkeypatch.setattr(settings, "RAG_PRIMARY_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(settings, "ENABLE_RERANK", False)
    attempts = []
    ledgers = []

    async def generate_answer(*, model, **kwargs):
        attempts.append(model)
        ledgers.append(get_active_token_budget_ledger())
        if len(attempts) == 1:
            if failure == "timeout":
                await asyncio.sleep(10)
            if failure == "rate_limit":
                response = httpx.Response(429, request=httpx.Request("POST", "https://fixture.invalid"))
                raise RateLimitError("limited", response=response, body=None)
            return "invalid", {}
        return json.dumps({
            "answer": "周五上线 [1]",
            "citations": [{"citation_id": "[1]", "quote": "周五上线"}],
        }), {"included": [{"content_ref": "retrieval:0", "truncated": False}]}

    service = RAGService(vector_fixture(), SimpleNamespace(generate_answer=generate_answer))
    result = await service.ask("什么时候上线？")
    assert attempts == [settings.LLM_MODEL, "backup-fixture"]
    assert ledgers[0] is ledgers[1] and ledgers[0] is not None
    assert "used_fallback_model" in result["degradation"]["actions"]
    assert result["answer_citations"][0]["anchor"]["status"] == "exact"


@pytest.mark.asyncio
async def test_stream_disconnect_closes_real_upstream_connection(monkeypatch):
    monkeypatch.setattr(settings, "RAG_FALLBACK_MODEL", "backup-fixture")
    monkeypatch.setattr(settings, "ENABLE_RERANK", False)
    monkeypatch.setattr(settings, "AGENT_HTTP_MAX_IN_FLIGHT", 1)
    started = asyncio.Event()
    closed = asyncio.Event()
    attempts = []

    async def upstream(reader, writer):
        try:
            headers = await reader.readuntil(b"\r\n\r\n")
            length = next(line.split(b":", 1)[1] for line in headers.splitlines()
                          if line.lower().startswith(b"content-length:"))
            body = await reader.readexactly(int(length))
            attempts.append(json.loads(body)["model"])
            started.set()
            if await reader.read() == b"":
                closed.set()
        finally:
            writer.close()
            await writer.wait_closed()

    session_closed = asyncio.Event()

    @asynccontextmanager
    async def session():
        try:
            yield object()
        finally:
            session_closed.set()

    async with await asyncio.start_server(upstream, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        llm = LLMService()
        llm.client = AsyncOpenAI(
            api_key="fixture", base_url=f"http://127.0.0.1:{port}/v1", max_retries=0,
            http_client=httpx.AsyncClient(trust_env=False),
        )
        monkeypatch.setattr(rag, "AsyncSessionLocal", session)
        monkeypatch.setattr(rag, "_build_rag_service", AsyncMock(
            return_value=RAGService(vector_fixture(), llm),
        ))
        response = await rag.rag_ask_stream(
            RAGAskRequest(question="测试断连"), SimpleNamespace(id=1, role="user"), None,
        )
        middleware = AgentConcurrencyMiddleware(response)
        scope = {"type": "http", "method": "POST", "path": "/api/v1/rag/ask-stream"}

        async def receive():
            await started.wait()
            blocked = AsyncMock()
            await middleware(scope, AsyncMock(), blocked)
            assert blocked.await_args_list[0].args[0]["status"] == 503
            return {"type": "http.disconnect"}

        send = AsyncMock()
        await asyncio.wait_for(middleware(scope, receive, send), timeout=5)
        await asyncio.wait_for(closed.wait(), timeout=5)
        assert middleware.in_flight == 0
        assert session_closed.is_set()
        assert attempts == [settings.LLM_MODEL]
        bodies = [call.args[0].get("body", b"") for call in send.await_args_list]
        assert any(b"retrieving" in body for body in bodies)
        assert all(b"event: result" not in body for body in bodies)
