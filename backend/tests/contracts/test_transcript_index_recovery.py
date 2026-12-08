from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.meeting_service import MeetingService
from app.services import task_queue


@pytest.mark.asyncio
async def test_index_retry_after_failed_enqueue_keeps_original_revision(monkeypatch):
    meeting = SimpleNamespace(
        raw_transcript="original", transcript_status=None, asr_original_transcript=None,
        transcript_revision=3, organizer_id=2, transcript_metadata={
            "index": {"status": "failed", "document_id": 9},
        },
    )
    db = SimpleNamespace(
        scalar=AsyncMock(return_value=SimpleNamespace(id=9, content="original", file_path="")),
        commit=AsyncMock(),
    )
    service = MeetingService(db)
    service.get_for_user = AsyncMock(return_value=meeting)
    service._invalidate_meeting = AsyncMock()
    enqueue = AsyncMock(return_value=SimpleNamespace(task_id="retry", status="pending"))
    monkeypatch.setattr(task_queue, "create_document_process_task", enqueue)
    monkeypatch.setattr(task_queue.task_queue_service, "has_active_document_processing", AsyncMock(return_value=False))
    monkeypatch.setattr(task_queue.task_queue_service, "get_task_status", AsyncMock(return_value=SimpleNamespace(
        task_id="retry", status="pending", progress=0,
    )))
    user = SimpleNamespace(id=2)

    assert (await service.retry_transcript_index(1, user))["task_id"] == "retry"
    assert (await service.retry_transcript_index(1, user))["status"] == "pending"
    assert meeting.transcript_revision == 3 and meeting.raw_transcript == "original"
    service.get_for_user.assert_any_await(1, user, write=True, lock=True)
    enqueue.assert_awaited_once_with(9, "", 2, idempotency_key="meeting:1:transcript:9")


@pytest.mark.asyncio
async def test_index_status_follows_vector_child_after_parent_completed(monkeypatch):
    service = MeetingService(SimpleNamespace())
    service.get_for_user = AsyncMock(return_value=SimpleNamespace(
        transcript_metadata={"index": {"document_id": 9, "task_id": "parent"}},
    ))
    monkeypatch.setattr(task_queue.task_queue_service, "get_task_status", AsyncMock(side_effect=[
        SimpleNamespace(status="completed", result={"vector_task_id": "child"}),
        SimpleNamespace(task_id="child", status="dead_letter", document_id=9, progress=20),
    ]))
    result = await service.transcript_index(1, SimpleNamespace(id=2))
    assert result["status"] == "dead_letter"
    assert result["task_id"] == "child"
