from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1.endpoints import feedback, rag
from app.schemas.rag import RAGAskRequest


def test_feedback_persists_answer_ids_and_accepts_legacy_query_parameters():
    app = FastAPI()
    app.include_router(feedback.router)
    user = SimpleNamespace(id=1)
    db = MagicMock()
    db.commit = AsyncMock()
    stored = []

    async def refresh(row):
        row.timestamp = datetime(2026, 12, 1)
        stored.append(row)

    db.refresh = AsyncMock(side_effect=refresh)
    result = MagicMock()
    result.scalars.return_value.all.return_value = stored
    db.execute = AsyncMock(return_value=result)
    app.dependency_overrides[feedback.get_db] = lambda: db
    app.dependency_overrides[feedback.get_current_user] = lambda: user
    app.dependency_overrides[feedback.get_admin_user] = lambda: user

    with TestClient(app) as client:
        for association in ({"answer_id": "answer-1"}, {"run_id": "run-1"}):
            response = client.post("/feedback", json={
                "input_text": "问题", "output_text": "回答", **association,
            })
            assert response.status_code == 200
        legacy = client.post("/feedback", params={"input_text": "旧问题", "output_text": "旧回答"})
        assert legacy.status_code == 200
        rows = client.get("/feedback").json()

    assert [row.context for row in stored] == [{"answer_id": "answer-1"}, {"run_id": "run-1"}, None]
    assert [(row["answer_id"], row["run_id"]) for row in rows] == [
        ("answer-1", None), (None, "run-1"), (None, None),
    ]


@pytest.mark.asyncio
async def test_rag_answer_id_is_unique_per_response_even_for_cached_results():
    cached_result = {"answer": "cached"}
    service = SimpleNamespace(ask=AsyncMock(return_value=cached_result))
    request = RAGAskRequest(question="问题")

    first = await rag._ask(request, None, service)
    second = await rag._ask(request, None, service)

    assert first["answer_id"] != second["answer_id"]
    assert cached_result == {"answer": "cached"}
