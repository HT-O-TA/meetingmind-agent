from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.exceptions import AppException
from app.services.asr_service import ASRResult, ASRSegment
from app.workers import audio_worker
from app.api.v1.endpoints import meetings as meeting_endpoints


@pytest.mark.asyncio
async def test_discard_ready_wav_keeps_original_evidence(monkeypatch):
    meeting = SimpleNamespace(
        transcript_revision=3,
        transcript_metadata={"index": {"document_id": 9}, "audio_candidate": {
            "task_id": "candidate", "status": "ready", "base_revision": 3,
        }},
        raw_transcript="original",
    )
    lookup = AsyncMock(return_value=meeting)
    monkeypatch.setattr(meeting_endpoints.MeetingService, "get_for_user", lookup)
    db = SimpleNamespace(commit=AsyncMock())
    user = SimpleNamespace(id=2)
    await meeting_endpoints.discard_meeting_audio_candidate(1, "candidate", db, user)
    lookup.assert_awaited_once_with(1, user, write=True, lock=True)
    assert meeting.transcript_metadata == {"index": {"document_id": 9}}
    assert meeting.transcript_revision == 3
    assert meeting.raw_transcript == "original"
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_candidate_cannot_apply_after_transcript_changes(monkeypatch):
    meeting = SimpleNamespace(
        transcript_revision=3,
        transcript_metadata={
            "audio_candidate": {"task_id": "candidate", "status": "ready", "base_revision": 2},
        },
    )
    monkeypatch.setattr(audio_worker.MeetingService, "get_for_user", AsyncMock(return_value=meeting))
    db = SimpleNamespace(commit=AsyncMock())

    with pytest.raises(AppException):
        await audio_worker.apply_audio_candidate(db, 1, SimpleNamespace(id=2), "candidate")

    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_index_failure_rolls_back_candidate_application(monkeypatch):
    meeting = SimpleNamespace(
        transcript_revision=2,
        transcript_metadata={
            "audio_candidate": {
                "task_id": "candidate", "status": "ready", "base_revision": 2, "evidence": {},
            },
        },
    )
    monkeypatch.setattr(audio_worker.MeetingService, "get_for_user", AsyncMock(return_value=meeting))
    persist = AsyncMock(side_effect=RuntimeError("index generation failed"))
    monkeypatch.setattr(audio_worker, "_persist_audio_evidence", persist)
    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())

    with pytest.raises(AppException):
        await audio_worker.apply_audio_candidate(db, 1, SimpleNamespace(id=2), "candidate")

    db.rollback.assert_awaited_once()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_transcribed_candidate_only_promotes_when_explicitly_applied(monkeypatch, tmp_path):
    task_id = "candidate"
    meeting = SimpleNamespace(
        id=1,
        organizer_id=2,
        department="engineering",
        transcript_revision=2,
        transcript_status="completed",
        transcript_metadata={
            "task_id": "old-audio",
            "index": {"document_id": 10, "status": "indexed", "indexed_revision": 2},
            "audio_candidate": {"task_id": task_id, "status": "pending", "base_revision": 2},
        },
        raw_transcript="Previous transcript",
        asr_original_transcript="Previous ASR result",
        summary="Existing summary",
        minutes="Existing minutes",
    )
    user = SimpleNamespace(id=2, role="user")
    db = SimpleNamespace(
        get=AsyncMock(return_value=user),
        execute=AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: meeting)),
        add_all=MagicMock(),
        commit=AsyncMock(),
        refresh=AsyncMock(),
    )
    session = MagicMock()
    session.__aenter__.return_value = db
    monkeypatch.setattr(audio_worker, "AsyncSessionLocal", lambda: session)
    monkeypatch.setattr(audio_worker.MeetingService, "get_for_user", AsyncMock(return_value=meeting))
    monkeypatch.setattr(audio_worker, "_safe_audio_path", lambda _: tmp_path / "audio.wav")
    monkeypatch.setattr(audio_worker, "cache_delete", AsyncMock())
    monkeypatch.setattr(audio_worker, "cache_delete_pattern", AsyncMock())
    monkeypatch.setattr(audio_worker, "invalidate_document_cache", AsyncMock())
    monkeypatch.setattr(audio_worker.task_queue_service, "update_task_status", AsyncMock(return_value=None))
    text = "会议定于周五发布。"
    result = ASRResult(
        text=text,
        segments=[ASRSegment(start_seconds=0, end_seconds=1, text=text, speaker="speaker_0")],
        speakers=[],
        model="test",
        package_version="test",
        device="cpu",
        audio_sha256="a" * 64,
        duration_seconds=1,
        sample_rate_hz=16000,
        channels=1,
        latency_seconds=0,
        initialization_seconds=0,
        inference_seconds=0,
        timestamp_source="test",
        diarization_available=False,
    )
    monkeypatch.setattr(audio_worker.funasr_service, "transcribe", AsyncMock(return_value=result))
    upsert = AsyncMock(return_value=SimpleNamespace(id=10))
    monkeypatch.setattr(audio_worker.DocumentService, "upsert_asr_evidence_document", upsert)
    monkeypatch.setattr(audio_worker.DocumentService, "get_vector_chunk_ids", AsyncMock(return_value=[1, 2]))

    await audio_worker.process_audio_task(task_id, {
        "meeting_id": meeting.id, "user_id": user.id, "replacement_candidate": True,
    })

    assert meeting.transcript_metadata["audio_candidate"]["transcript"] == text
    assert meeting.transcript_metadata["index"]["indexed_revision"] == 2
    assert meeting.raw_transcript == "Previous transcript"
    assert meeting.transcript_status == "completed"
    assert meeting.transcript_revision == 2
    upsert.assert_not_awaited()
    db.add_all.assert_not_called()

    await audio_worker.apply_audio_candidate(db, meeting.id, user, task_id)
    await audio_worker.apply_audio_candidate(db, meeting.id, user, task_id)

    assert meeting.raw_transcript == text
    assert meeting.transcript_revision == 3
    assert meeting.transcript_metadata["index"]["indexed_revision"] == 3
    assert "audio_candidate" not in meeting.transcript_metadata
    assert meeting.minutes == "Existing minutes"
    upsert.assert_awaited_once()
    assert upsert.await_args.kwargs["commit"] is False
    db.add_all.assert_called_once()
