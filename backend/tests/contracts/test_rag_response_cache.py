import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core import cache_init
from app.core.config import settings
from app.core.security import AccessContext
from app.services.llm_service import LLMService
from app.services.rag_service import RAGService


@pytest.mark.asyncio
async def test_rag_response_cache_rechecks_evidence_and_isolates_scope(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_RERANK", False)
    monkeypatch.setattr(settings, "RAG_FALLBACK_MODEL", "")
    entries = {}

    async def setex(key, ttl, value):
        assert ttl == settings.LLM_CACHE_TTL
        entries[key] = value

    redis = SimpleNamespace(get=AsyncMock(side_effect=entries.get), setex=AsyncMock(side_effect=setex))
    monkeypatch.setattr(cache_init, "_redis", redis)
    monkeypatch.setattr(cache_init, "_llm_cache_enabled", True)
    chunk = {"chunk_id": 1, "chunk_text": "项目周五上线。"}
    vector = SimpleNamespace(search_with_multi_retrieval=AsyncMock(return_value=[chunk]))
    llm = LLMService()
    llm.chat = AsyncMock(return_value=json.dumps({
        "answer": "周五上线 [1]",
        "citations": [{"citation_id": "[1]", "quote": "周五上线"}],
    }))
    service = RAGService(vector, llm)
    owner = AccessContext(user_id=1, department="研发")

    first = await service.ask("何时上线？", access_context=owner)
    second = await service.ask("何时上线？", access_context=owner)
    assert not first["provenance"]["llm_response_cache_hit"]
    assert second["provenance"]["llm_response_cache_hit"]
    assert second["answer_citations"] == first["answer_citations"]
    assert llm.chat.await_count == 1
    assert vector.search_with_multi_retrieval.await_count == 2

    await service.ask("何时上线？", access_context=AccessContext(user_id=2, department="研发"))
    await service.ask("何时上线？", access_context=AccessContext(user_id=1, department="财务"))
    assert llm.chat.await_count == 3

    for key in entries:
        entries[key] = '{"answer":"坏引用 [99]","citations":[]}'
    recovered = await service.ask("何时上线？", access_context=owner)
    assert recovered["answer"] == first["answer"]
    assert not recovered["provenance"]["llm_response_cache_hit"]
    assert llm.chat.await_count == 4

    chunk["chunk_text"] = "项目周六上线。"
    changed = await service.ask("何时上线？", access_context=owner)
    assert not changed["provenance"]["llm_response_cache_hit"]
    assert changed["answer_citations"][0]["anchor"]["status"] == "paragraph"
    assert llm.chat.await_count == 5
    assert redis.setex.await_count == 4

    redis.get.side_effect = ConnectionError("fixture Redis unavailable")
    failed_cache = await service.ask("何时上线？", access_context=owner)
    assert not failed_cache["provenance"]["llm_response_cache_hit"]
    assert llm.chat.await_count == 6
