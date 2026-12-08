from types import SimpleNamespace
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.core.exceptions import AppException
from app.schemas.meeting import MeetingDraftSave, MeetingResultEdit
from app.services.meeting_draft_service import MeetingDraftService


def make_save(version: str) -> MeetingDraftSave:
    return MeetingDraftSave(
        draft_id=uuid4(),
        evidence_version=version,
        minutes={"content": "Reviewed minutes"},
        todos=[{"content": "Update the project plan", "source_id": "speech:999"}],
        constraints=[],
        controversies=[],
    )


def make_service(version: str):
    db = MagicMock()
    db.execute = AsyncMock(return_value=SimpleNamespace(all=lambda: []))
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    meeting = SimpleNamespace(transcript_metadata={}, transcript_status=None, minutes=None)
    service = MeetingDraftService(db)
    service.get_for_user = AsyncMock(return_value=meeting)
    service._evidence = AsyncMock(return_value=([
        {"source_id": "speech:1", "source_type": "speech", "text": "Update the project plan."}
    ], version))
    service._invalidate_meeting = AsyncMock()
    return service, db, meeting


@pytest.mark.asyncio
async def test_saved_result_edit_preserves_todos_and_requires_current_version():
    service, db, meeting = make_service("a" * 64)
    meeting.updated_at = datetime.now(timezone.utc)
    meeting.transcript_metadata = {"structured_draft": {
        "todos": [{"content": "Existing todo"}],
        "minutes": {"content": "Original", "source_id": "speech:1"},
        "constraints": [{"content": "Keep", "source_id": "speech:2"}],
    }}
    edit = MeetingResultEdit(
        expected_updated_at=meeting.updated_at, minutes="Revised",
        constraints=[{"content": "Keep"}, {"content": "New"}], controversies=[],
    )
    await service.revise_result(1, SimpleNamespace(id=7), edit)
    saved = meeting.transcript_metadata["structured_draft"]
    assert meeting.minutes == "Revised"
    assert saved["todos"] == [{"content": "Existing todo"}]
    assert saved["constraints"][0]["source_id"] == "speech:2"
    assert saved["constraints"][1]["source_type"] == "unknown"
    assert "source_id" not in saved["minutes"]
    db.add.assert_not_called()
    meeting.updated_at = datetime(2000, 1, 1, tzinfo=timezone.utc)
    with pytest.raises(AppException) as denied:
        await service.revise_result(1, SimpleNamespace(id=7), edit)
    assert denied.value.code == 409
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_confirmed_draft_replay_does_not_duplicate_todos(monkeypatch):
    monkeypatch.setattr(
        "app.services.meeting_draft_service.cache_delete_pattern", AsyncMock()
    )
    version = "a" * 64
    service, db, meeting = make_service(version)
    draft = make_save(version)

    await service.save_draft(10, MagicMock(), draft.model_copy(deep=True))
    await service.save_draft(10, MagicMock(), draft.model_copy(deep=True))

    db.add.assert_called_once()
    db.commit.assert_awaited_once()
    assert db.add.call_args.args[0].source_speech_id is None
    assert meeting.minutes == "Reviewed minutes"
    assert str(draft.draft_id) in meeting.transcript_metadata["draft_receipts"]


@pytest.mark.asyncio
async def test_draft_cannot_write_after_its_evidence_changes():
    service, db, meeting = make_service("b" * 64)

    with pytest.raises(AppException, match="会议证据已更新"):
        await service.save_draft(10, MagicMock(), make_save("a" * 64))

    assert meeting.minutes is None
    db.add.assert_not_called()
    db.commit.assert_not_awaited()
