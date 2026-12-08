from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.api.v1.endpoints import tasks, tool_audits
from app.core.config import settings


@pytest.mark.asyncio
async def test_audit_projection_is_owner_scoped_and_excludes_raw_payloads():
    public_row = {"id": "audit-1", "tool_name": "jira", "status": "completed"}
    db = SimpleNamespace(execute=AsyncMock(return_value=Mock(
        mappings=Mock(return_value=[public_row]),
    )))
    user = SimpleNamespace(id=7, role="user")
    result = await tool_audits.list_tool_audits("run-1", 20, user, db)

    query = db.execute.await_args.args[0].compile()
    assert "tool_execution_audits.user_id =" in str(query)
    assert 7 in query.params.values()
    for private_field in ("arguments_json", "result_json", "error_message", "idempotency_key"):
        assert private_field not in str(query)
    assert result.data == [public_row]


@pytest.mark.asyncio
async def test_confirmation_audit_is_resolved_from_the_owned_confirmation(monkeypatch):
    public_row = {"id": "audit-1", "tool_name": "jira", "status": "succeeded"}
    db = SimpleNamespace(execute=AsyncMock(return_value=Mock(
        mappings=Mock(return_value=[public_row]),
    )))
    get_request_status = AsyncMock(return_value={
        "status": "approved",
        "details": {"agent_run_id": "run-1", "idempotency_key": "call-1"},
    })
    monkeypatch.setattr(
        "app.agents.human_in_the_loop.hitl_service.get_request_status", get_request_status,
    )
    user = SimpleNamespace(id=7, role="user")

    result = await tool_audits.list_tool_audits(
        "run-1", 20, user, db, confirmation_request_id="confirm-1",
    )

    get_request_status.assert_awaited_once_with("confirm-1", 7)
    query = db.execute.await_args.args[0].compile()
    assert {"run-1", "call-1", "approved", 7}.issubset(query.params.values())
    assert result.data == [public_row]

    get_request_status.return_value = None
    db.execute.reset_mock()
    result = await tool_audits.list_tool_audits(
        "run-1", 20, user, db, confirmation_request_id="confirm-1",
    )
    db.execute.assert_not_awaited()
    assert result.data == []


@pytest.mark.asyncio
async def test_recent_audits_are_owner_scoped_even_for_admin():
    db = SimpleNamespace(execute=AsyncMock(return_value=Mock(mappings=Mock(return_value=[]))))
    await tool_audits.list_tool_audits(None, 20, SimpleNamespace(id=17, role="admin"), db)
    query = db.execute.await_args.args[0].compile()
    assert "tool_execution_audits.user_id =" in str(query)
    assert "tool_execution_audits.agent_run_id =" not in str(query)
    assert 17 in query.params.values()


@pytest.mark.asyncio
async def test_audio_availability_does_not_access_broker_when_disabled(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_ASR", False)
    broker = AsyncMock()
    monkeypatch.setattr(tasks, "get_rabbitmq", broker)
    result = await tasks.audio_availability(SimpleNamespace(id=1))
    assert result.data == {"enabled": False, "reason": "disabled"}
    broker.assert_not_awaited()
