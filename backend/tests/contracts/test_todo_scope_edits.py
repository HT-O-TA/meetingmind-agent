from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.schemas.todo import TodoUpdate
from app.services.todo_service import TodoService


@pytest.mark.asyncio
async def test_clearing_todo_due_date_preserves_fields_that_were_not_submitted():
    db = SimpleNamespace(commit=AsyncMock(), refresh=AsyncMock())
    service = TodoService(db)
    todo = SimpleNamespace(due_date="old deadline", description="keep this", meeting_id=7)
    service.get_for_user = AsyncMock(return_value=todo)
    service._invalidate_stats = AsyncMock()
    await service.update(9, TodoUpdate(due_date=None), SimpleNamespace(id=1))
    assert todo.due_date is None
    assert todo.description == "keep this"
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_todo_write_flags_reuse_backend_write_scope_for_a_single_page():
    db = SimpleNamespace(scalars=AsyncMock(return_value=Mock(all=Mock(return_value=[3]))))
    service = TodoService(db)
    rows = [SimpleNamespace(id=3), SimpleNamespace(id=4)]
    assert await service.writable_ids(rows, SimpleNamespace(id=7, role="user", department="Shared")) == {3}
    query = db.scalars.await_args.args[0].compile()
    assert "meetings.organizer_id" in str(query)
    assert "todo_items.assignee_id" in str(query)
    assert "Shared" not in query.params.values()
    assert await service.writable_ids(rows, SimpleNamespace(id=7, role="readonly")) == set()
    db.scalars.assert_awaited_once()
