import csv
import io
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.core.exceptions import AppException
from app.schemas.user import AdminUserUpdate
from app.services.meeting_export import export_meeting
from app.services.user_service import UserService


def test_meeting_exports_only_reviewed_outputs_and_escapes_formula_cells():
    meeting = SimpleNamespace(
        title="Weekly", minutes="Saved minutes", raw_transcript="Do not include this transcript",
        transcript_metadata={
            "structured_draft": {"constraints": [{"content": "Use local data"}], "controversies": []},
            "audio_candidate": {"transcript": "Do not include this candidate"},
        },
    )
    todo = SimpleNamespace(
        title="  =SUM(1,2)", assignee_name="Owner", due_date=None, priority="high", status="pending",
    )
    markdown = export_meeting(meeting, [todo], "markdown")
    assert "Saved minutes" in markdown and "Use local data" in markdown
    assert "Do not include" not in markdown
    csv_rows = list(csv.reader(io.StringIO(export_meeting(meeting, [todo], "csv"))))
    assert csv_rows[1][0] == "'  =SUM(1,2)"
    assert csv_rows[1][1] == "Owner"


@pytest.mark.asyncio
async def test_admin_cannot_disable_self_or_demote_last_admin():
    actor = SimpleNamespace(id=2, role="admin", is_active=True, department=None)
    db = SimpleNamespace(execute=AsyncMock(), scalar=AsyncMock(side_effect=[actor, actor, None]),
                         add=Mock(), commit=AsyncMock())
    service = UserService(db)
    with pytest.raises(AppException) as self_disabled:
        await service.admin_update(actor.id, AdminUserUpdate(is_active=False), actor.id)
    assert self_disabled.value.code == 409
    with pytest.raises(AppException) as last_admin:
        await service.admin_update(actor.id, AdminUserUpdate(role="user"), actor.id)
    assert last_admin.value.code == 409
    db.add.assert_not_called()
    db.commit.assert_not_awaited()
