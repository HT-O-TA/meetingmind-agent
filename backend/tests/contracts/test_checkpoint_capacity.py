from unittest.mock import AsyncMock, MagicMock

import pytest

from app.agents.agent_service import AgentService
from app.agents.checkpoint import (
    PersistentCheckpointSaver,
    pending_checkpoint_namespace,
    save_pending_checkpoint,
)
from app.agents.human_in_the_loop import ConfirmationType, HumanInTheLoopService
from app.agents.session_context import SessionContext


@pytest.mark.asyncio
async def test_pending_checkpoint_keeps_only_recovery_data(tmp_path):
    saver = PersistentCheckpointSaver(tmp_path / "checkpoints.pkl")
    context = SessionContext(user_id=7, session_id="sess", conversation_id="conv")
    state = {
        "agent_run_id": "paused",
        "question": "确认操作",
        "pending_action": {"source": "tool", "confirmation_request_id": "approval"},
        "confirmation_status": "pending",
        "context": [{"content": "x" * 2_100_000}],
        "raw_context": ["private history"],
    }
    await save_pending_checkpoint(saver, context.get_config(run_id="paused"), state)
    saved = saver.get_tuple(context.get_config(run_id="paused")).checkpoint["channel_values"]
    assert saved["question"] == state["question"]
    assert saved["pending_action"] == state["pending_action"]
    assert not saved.get("context")
    assert not saved.get("raw_context")
    assert saver.path.stat().st_size < 10_000


@pytest.mark.asyncio
async def test_read_only_turns_keep_history_without_writing_checkpoints(tmp_path, monkeypatch):
    from app.agents import agent_service
    from app.core.security import AccessContext

    saver = PersistentCheckpointSaver(tmp_path / "checkpoints.pkl")
    graph = MagicMock()
    context = SessionContext(
        user_id=7, session_id="sess", conversation_id="conv", task_id="qa",
        access_scope=AccessContext(user_id=7).cache_scope(),
    )

    async def answer(state, config):
        if state["question"] == "你提到的第二项，原文是怎么说的？":
            assert "用户体验" in str(state["raw_context"])
        return {**state, "answer": "第一项是借贷模型，第二项是用户体验。",
                "context": [{"content": "x" * 2_100_000}]}

    graph.ainvoke = AsyncMock(side_effect=answer)
    compile_graph = MagicMock(return_value=graph)
    monkeypatch.setattr(agent_service, "create_agent_graph", compile_graph)
    service = AgentService(MagicMock(), MagicMock(), checkpointer=saver)
    for question in ["相比 Compound，他们希望改进哪些方面？", "你提到的第二项，原文是怎么说的？"] * 4:
        assert (await service.process_query_with_context(question, context)).success
    assert compile_graph.call_args.kwargs == {"recovery_saver": saver}
    assert not saver.path.exists()


@pytest.mark.asyncio
async def test_confirmation_checkpoint_written_before_request_is_visible(tmp_path, monkeypatch):
    context = SessionContext(user_id=7, session_id="sess", conversation_id="conv")
    service = HumanInTheLoopService()
    redis = MagicMock()
    redis.set = AsyncMock()
    monkeypatch.setattr(service, "_get_redis", AsyncMock(return_value=redis))
    details = {"source": "tool", "user_id": 7, "thread_id": context.thread_id, "agent_run_id": "run"}
    state = {"agent_run_id": "run", "thread_id": context.thread_id, "pending_action": details}
    with pytest.raises(OSError):
        await service.request_confirmation(
            ConfirmationType.CRITICAL_ACTION, "tool", "confirm", details=details, resume_state=state,
            recovery_saver=MagicMock(aput=AsyncMock(side_effect=OSError("disk full"))),
        )
    redis.set.assert_not_awaited()

    saver = PersistentCheckpointSaver(tmp_path / "checkpoints.pkl")
    request_id = await service.request_confirmation(
        ConfirmationType.CRITICAL_ACTION, "tool", "confirm", details=details, resume_state=state,
        recovery_saver=saver,
    )
    config = context.get_config(run_id="run")
    config["configurable"]["checkpoint_ns"] = pending_checkpoint_namespace("run", request_id)
    saved = saver.get_tuple(config)
    assert saved.checkpoint["channel_values"]["pending_action"]["confirmation_request_id"] == request_id
