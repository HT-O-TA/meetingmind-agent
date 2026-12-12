import hashlib
import json
from unittest.mock import AsyncMock, Mock

import pytest

from app.agents.nodes import AgentNodes
from app.agents.session_context import SessionContext
from app.core.middleware import bind_task_request_id
from app.services.embedding_service import EmbeddingService


def test_answer_citations_require_exact_visible_source_and_excerpt():
    evidence = {"[1]": {"chunk_id": 8, "text_excerpt": "第二项是改善用户体验。"}}
    answer = {"answer": "第二项是用户体验 [1]", "citations": [
        {"citation_id": "[1]", "quote": "改善用户体验"},
    ]}
    assert AgentNodes._verified_qa(json.dumps(answer), evidence)[1][0]["chunk_id"] == 8
    answer["citations"][0]["quote"] = "改善用户留存"
    assert AgentNodes._verified_qa(json.dumps(answer), evidence) is None
    answer["citations"] = []
    assert AgentNodes._verified_qa(json.dumps(answer), evidence) is None


def test_remote_failure_and_success_get_different_embedding_models(monkeypatch):
    monkeypatch.setenv("EMBEDDING_API_MODEL", "text-embedding-v3")
    service = EmbeddingService.__new__(EmbeddingService)
    service.use_fallback = True
    service._remote_encode = Mock(side_effect=[[[1.0] * 1024], None])
    service._fallback_encode = Mock(return_value=[1.0] * 100)
    remote, remote_model = service.encode_batch_with_model(["会议"])
    fallback, fallback_model = service.encode_batch_with_model(["会议"])
    assert (len(remote[0]), remote_model) == (1024, "text-embedding-v3")
    assert (len(fallback[0]), fallback_model) == (100, "fallback-word-frequency-v1")


@pytest.mark.asyncio
async def test_follow_up_prioritizes_only_revalidated_history():
    vector = Mock()
    vector._fetch_chunks_from_pg = AsyncMock(return_value=[
        {"id": 8, "chunk_text": "第二项是改善用户体验。"},
        {"id": 9, "chunk_text": "已修订的证据。"},
    ])
    nodes = AgentNodes(Mock(), Mock(vector_search_service=vector))
    nodes._screen_untrusted_content = AsyncMock(return_value=True)
    nodes._load_project_profile = AsyncMock()
    nodes._retrieve_context = AsyncMock(return_value=[{"chunk_id": 10, "content": "其他材料"}])
    digest = hashlib.sha256("第二项是改善用户体验。".encode()).hexdigest()
    result = await nodes.retrieve_node({
        "question": "你提到的第二项，原文是怎么说的？",
        "raw_context": ["上轮回答：第二项是用户体验。"],
        "history_evidence": {"8": digest, "9": "stale"},
        "access_scope": {"user_id": 1},
    })
    assert [item["chunk_id"] for item in result["citations"]] == [8, 10]
    assert "用户体验" in nodes._retrieve_context.await_args.kwargs["question"]
    assert vector._fetch_chunks_from_pg.await_args.kwargs["access_context"].user_id == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("exception", "stage"), [
    (ValueError("checkpoint file exceeds AGENT_CHECKPOINT_MAX_BYTES (2023366 > 2000000)"), "checkpoint"),
    (TimeoutError("private provider payload"), "model"),
])
async def test_failure_details_are_safe_and_keep_request_id(monkeypatch, tmp_path, exception, stage):
    from app.agents import agent_service
    from app.agents.checkpoint import PersistentCheckpointSaver

    graph = Mock(ainvoke=AsyncMock(side_effect=exception))
    monkeypatch.setattr(agent_service, "create_agent_graph", Mock(return_value=graph))
    service = agent_service.AgentService(
        Mock(), Mock(), checkpointer=PersistentCheckpointSaver(tmp_path / "checkpoint.pkl"),
    )
    with bind_task_request_id("a" * 32):
        result = await service.process_query_with_context(
            "查找会议证据", SessionContext(user_id=1, session_id="s", conversation_id="c"),
        )
    assert not result.success
    assert result.failure["request_id"] == "a" * 32
    assert result.failure["stage"] == stage
    assert "private provider payload" not in str(result.failure)
    if stage == "checkpoint":
        assert result.failure["max_bytes"] == 2_000_000
