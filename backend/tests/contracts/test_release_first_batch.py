import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.config import settings
from app.services.document_service import DocumentService
from app.services.rag_service import RAGService


@pytest.mark.asyncio
@pytest.mark.parametrize("indexed, expected", [(True, "parsed"), (False, "index_failed")])
async def test_document_status_exposes_indexing_result(monkeypatch, indexed, expected):
    db = AsyncMock()
    service = DocumentService(db)
    monkeypatch.setattr(service, "_create_vector_chunks", AsyncMock(return_value=indexed))
    doc = SimpleNamespace(id=1, meeting_id=2, department="Docs", status="parsed")

    await service._index_document(doc, "parsed content")

    assert doc.status == expected
    assert db.commit.await_count == int(not indexed)


@pytest.mark.asyncio
@pytest.mark.parametrize("answer, rejected, ids", [
    ("Supported [1]", False, ["[1]"]),
    ("Unseen [2]", True, ["[1]", "[2]"]),
    ("Out of range [99]", True, ["[1]", "[2]"]),
    ("No explicit reference", False, []),
])
async def test_rag_citations_must_reference_evidence_seen_by_model(monkeypatch, answer, rejected, ids):
    monkeypatch.setattr(settings, "ENABLE_RERANK", False)
    vector = SimpleNamespace(search_with_multi_retrieval=AsyncMock(return_value=[
        {"chunk_id": 1, "chunk_text": "First evidence"},
        {"chunk_id": 2, "chunk_text": "Second evidence"},
    ]))
    llm = SimpleNamespace(
        generate_answer=AsyncMock(return_value=(
            json.dumps({
                "answer": answer,
                "citations": [
                    {"citation_id": reference, "quote": "First evidence"}
                    for reference in RAGService._answer_references(answer)
                ],
            }),
            {"included": [{"content_ref": "retrieval:0", "truncated": False}]},
        )),
    )

    result = await RAGService(vector, llm).ask("question")

    assert len(result["citations"]) == 2
    assert ("invalid_answer_citations" in result["degradation"]["reasons"]) is rejected
    assert [item["citation_id"] for item in result["answer_citations"]] == ids
    assert (result["answer"] != answer) is rejected


@pytest.mark.asyncio
@pytest.mark.parametrize("quote, truncated, status, original", [
    ("周五上线。", False, "exact", "周五上线。"),
    ("周五 上线.", False, "normalized", "周五上线。"),
    ("周五", False, "paragraph", None),
    ("周五上线。", True, "paragraph", None),
    ("周六上线。", False, "paragraph", None),
    (42, False, None, None),
])
async def test_rag_quote_is_anchored_or_safely_degraded(monkeypatch, quote, truncated, status, original):
    monkeypatch.setattr(settings, "ENABLE_RERANK", False)
    text = "📌周五确认，周五上线。"
    vector = SimpleNamespace(search_with_multi_retrieval=AsyncMock(return_value=[
        {"chunk_id": 1, "chunk_text": text},
    ]))
    llm = SimpleNamespace(generate_answer=AsyncMock(return_value=(
        json.dumps({"answer": "上线 [1]", "citations": [{"citation_id": "[1]", "quote": quote}]}),
        {"included": [{"content_ref": "retrieval:0", "truncated": truncated}]},
    )))

    result = await RAGService(vector, llm).ask("question")

    anchor = result["answer_citations"][0]["anchor"]
    if status is None:
        assert anchor is None
        assert "invalid_answer_citations" in result["degradation"]["reasons"]
    else:
        assert anchor["status"] == status
        if original is None:
            assert anchor["start"] is None and anchor["end"] is None
        else:
            assert text[anchor["start"]:anchor["end"]] == original
