from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.core.exceptions import AppException
from app.services.meeting_service import MeetingService


@pytest.mark.asyncio
async def test_document_link_picker_counts_only_editable_meetings():
    db = SimpleNamespace(execute=AsyncMock(side_effect=[
        Mock(scalar=Mock(return_value=0)),
        Mock(scalars=Mock(return_value=Mock(all=Mock(return_value=[])))),
    ]))
    service = MeetingService(db)
    user = SimpleNamespace(id=7, role="user", department="Shared")
    await service.list_meetings(page=6, keyword="Older", current_user=user, editable_only=True)
    for call in db.execute.await_args_list:
        query = call.args[0].compile()
        assert 7 in query.params.values()
        assert "%Older%" in query.params.values()
        assert "Shared" not in query.params.values()
    user.role = "readonly"
    with pytest.raises(AppException) as denied:
        await service.list_meetings(current_user=user, editable_only=True)
    assert denied.value.code == 403
