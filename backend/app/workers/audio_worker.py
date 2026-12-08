"""音频任务消费者：FunASR → 会议证据 → 可核验规则初稿。"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import cache_delete, cache_delete_pattern
from app.core.config import settings
from app.core.exceptions import AppException
from app.core.security import is_admin_user, user_role_value
from app.db.database import AsyncSessionLocal
from app.models.meeting import Meeting, SpeechRecord
from app.models.user import User
from app.services.asr_service import ASRResult, ASRSegment, funasr_service
from app.services.asr_evidence_service import (
    ASRScreeningResult,
    ScreenedASRSegment,
    build_asr_metadata,
    screen_asr_result,
)
from app.services.document_service import DocumentService
from app.services.meeting_service import MeetingService
from app.services.task_queue import TaskStatus, task_queue_service
from app.services.text_process_service import TextProcessService
from app.services.vector_cache_manager import invalidate_document_cache
from app.utils.cache_utils import make_cache_key


logger = logging.getLogger(__name__)


async def _mark_transcript_failed(
    task_id: str,
    payload: dict[str, Any],
    error: Exception,
) -> None:
    """ASR 失败状态必须同时落到会议证据，不能只留在 Redis。"""
    try:
        meeting_id = int(payload.get("meeting_id"))
    except (TypeError, ValueError):
        return
    async with AsyncSessionLocal() as db:
        meeting = (await db.execute(
            select(Meeting).where(Meeting.id == meeting_id).with_for_update()
        )).scalar_one_or_none()
        if meeting is None:
            return
        metadata = dict(meeting.transcript_metadata or {})
        is_candidate = bool(payload.get("replacement_candidate"))
        field = "audio_candidate" if is_candidate else "ingestion"
        ingestion = dict(metadata.get(field) or {})
        if ingestion.get("task_id") != task_id or ingestion.get("status") == "ready":
            return
        if not is_candidate and meeting.transcript_status == "completed":
            return
        ingestion.update(
            task_id=task_id,
            status="failed",
            failed_at=datetime.now(timezone.utc).isoformat(),
            error_category=error.__class__.__name__,
            error=str(error)[:500],
        )
        metadata[field] = ingestion
        meeting.transcript_metadata = metadata
        if not is_candidate:
            meeting.transcript_status = "failed"
        await db.commit()
    await cache_delete(make_cache_key("meetings", "detail", meeting_id))
    await cache_delete_pattern("meetings:list:*")


def _safe_audio_path(value: str) -> Path:
    path = Path(value).resolve(strict=True)
    audio_root = (Path(settings.UPLOAD_DIR) / "audio").resolve()
    try:
        path.relative_to(audio_root)
    except ValueError as exc:
        raise PermissionError("音频任务路径不在受管上传目录") from exc
    if path.suffix.lower() != ".wav":
        raise ValueError("音频任务只允许 WAV")
    return path


def _draft_outputs(transcript: str) -> tuple[str, str, list[dict[str, Any]]]:
    """规则抽取只是阶段 5 前的可复核初稿，不能标成模型质量结果。"""
    processor = TextProcessService()
    summary = processor.generate_summary(transcript, max_length=500)
    candidates = processor.extract_todo_items(transcript)
    candidate_lines = [
        f"- {item['title']}（负责人：{item.get('assignee') or '待确认'}）"
        for item in candidates
    ] or ["- 未由规则命中待办；请人工复核原始转写。"]
    minutes = "\n".join(
        [
            "# 自动纪要初稿（规则抽取，需人工核验）",
            "",
            "## 摘要",
            summary or "未生成可靠摘要，请阅读带时间戳的转写证据。",
            "",
            "## 待办候选",
            *candidate_lines,
        ]
    )
    return summary, minutes, candidates



async def _persist_audio_evidence(
    db: AsyncSession,
    meeting: Meeting,
    task_id: str,
    user_id: int,
    evidence: dict[str, Any],
    *,
    atomic: bool,
) -> tuple[dict[str, Any], int]:
    meeting_id = meeting.id
    result = ASRResult.model_validate(evidence["asr"])
    screening = ASRScreeningResult([
        ScreenedASRSegment(
            index=item["index"],
            segment=ASRSegment.model_validate(item["segment"]),
            security_status=item["security_status"],
            security_reason=item["security_reason"],
            content_sha256=item["content_sha256"],
        )
        for item in evidence["screened_segments"]
    ])
    original_filename = evidence["original_filename"]
    source_metadata = evidence["source_metadata"]
    safe_transcript = screening.safe_transcript
    summary, minutes, todo_candidates = _draft_outputs(safe_transcript)
    previous_metadata = dict(meeting.transcript_metadata or {})
    evidence_version = int(meeting.transcript_revision or 0) + 1
    metadata = build_asr_metadata(
        result=result,
        screening=screening,
        task_id=task_id,
        meeting_id=meeting_id,
        original_filename=original_filename,
        source_metadata=source_metadata,
        evidence_version=evidence_version,
        previous_metadata=previous_metadata,
    )
    metadata["ingestion"] = {
        **{
            key: value
            for key, value in (previous_metadata.get("audio_candidate" if atomic else "ingestion") or {}).items()
            if key in {"submitted_at", "source_filename", "source_content_type", "source_size_bytes", "duration_seconds"}
        },
        "task_id": task_id,
        "status": "completed",
        "completed_at": datetime.now(timezone.utc).isoformat(),
    }
    metadata["postprocess"] = {
        "method": "extractive_rules_v1",
        "quality_status": "draft_requires_human_review",
        "todo_candidates": todo_candidates,
    }
    for key in ("draft_receipts", "structured_draft"):
        if key in previous_metadata:
            metadata[key] = previous_metadata[key]

    # 保留曾被待办引用的发言 ID 和审计记录，并将旧发言排除出当前证据。
    await db.execute(
        update(SpeechRecord).where(
            SpeechRecord.meeting_id == meeting_id,
            SpeechRecord.source_type.in_(["asr", "asr_corrected"]),
        ).values(source_type="asr_superseded")
    )
    await MeetingService(db)._retire_manual_transcripts(meeting_id)
    db.add_all(
        [
            SpeechRecord(
                meeting_id=meeting_id,
                speaker_name=item.segment.speaker,
                content=item.segment.text,
                start_time_offset=item.segment.start_seconds,
                end_time_offset=item.segment.end_seconds,
                sequence=item.index,
                source_type="asr",
                source_task_id=task_id,
                security_status=item.security_status,
                security_reason=item.security_reason,
                content_sha256=item.content_sha256,
            )
            for item in screening.segments
        ]
    )
    meeting.asr_original_transcript = result.text
    meeting.raw_transcript = safe_transcript or None
    meeting.summary = meeting.summary or summary
    meeting.minutes = meeting.minutes or minutes
    meeting.transcript_revision = evidence_version
    if not atomic:
        meeting.transcript_metadata = {**metadata}
        await db.commit()

    document_service = DocumentService(db)
    if screening.index_text:
        evidence_document = await document_service.upsert_asr_evidence_document(
            meeting_id=meeting_id,
            uploader_id=user_id,
            department=meeting.department,
            original_filename=original_filename,
            content=screening.index_text,
            task_id=task_id,
            evidence_version=evidence_version,
            audio_sha256=result.audio_sha256,
            commit=not atomic,
        )
        chunks = await document_service.get_vector_chunk_ids(evidence_document.id)
        metadata["index"] = {
            "status": "indexed" if chunks else "rebuild_required",
            "document_id": evidence_document.id,
            "indexed_revision": evidence_version if chunks else None,
            "chunk_count": len(chunks),
            "reason": None if chunks else "no_vector_chunks_created",
        }
    else:
        invalidated_document_id = await document_service.invalidate_asr_evidence_document(
            meeting_id, "all_segments_quarantined_or_empty"
        )
        metadata["index"]["document_id"] = invalidated_document_id
    if not atomic:
        meeting = await MeetingService(db).get_by_id(meeting_id, lock=True)
        metadata = {**(meeting.transcript_metadata or {}), "index": metadata["index"]}
    meeting.transcript_metadata = metadata
    meeting.transcript_status = "completed"
    return metadata, evidence_version


async def apply_audio_candidate(
    db: AsyncSession, meeting_id: int, user: User, task_id: str,
) -> Meeting:
    meeting = await MeetingService(db).get_for_user(meeting_id, user, write=True, lock=True)
    current = meeting.transcript_metadata or {}
    candidate = current.get("audio_candidate") or {}
    if current.get("applied_audio_candidate") == task_id:
        return meeting
    if candidate.get("task_id") != task_id or candidate.get("status") != "ready":
        raise AppException("该 WAV 候选尚未就绪或已被替代", 409)
    if candidate["base_revision"] != int(meeting.transcript_revision or 0):
        raise AppException("会议原文已更新，请重新上传 WAV 后确认替换", 409)

    old_document_id = (current.get("index") or {}).get("document_id")
    try:
        metadata, _ = await _persist_audio_evidence(
            db, meeting, task_id, candidate.get("uploader_id", user.id), candidate["evidence"], atomic=True,
        )
        meeting.transcript_metadata = {**metadata, "applied_audio_candidate": task_id}
        await db.commit()
    except Exception as exc:
        await db.rollback()
        logger.exception("Unable to apply WAV candidate meeting=%s task=%s", meeting_id, task_id)
        raise AppException("WAV 候选应用失败，原证据已保留。可重新确认应用。", 503) from exc

    for document_id in {old_document_id, metadata["index"].get("document_id")} - {None}:
        await invalidate_document_cache(document_id)
    await cache_delete(make_cache_key("meetings", "detail", meeting_id))
    await cache_delete_pattern("meetings:list:*")
    await db.refresh(meeting)
    return meeting


async def process_audio_task(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    meeting_id = int(payload["meeting_id"])
    user_id = int(payload["user_id"])
    source_metadata = dict(payload.get("source_metadata") or {})
    is_candidate = bool(payload.get("replacement_candidate"))

    await task_queue_service.update_task_status(task_id, TaskStatus.PROCESSING, progress=10)
    async with AsyncSessionLocal() as db:
        meeting = (await db.execute(
            select(Meeting).where(Meeting.id == meeting_id).with_for_update()
        )).scalar_one_or_none()
        user = await db.get(User, user_id)
        if not meeting:
            raise LookupError("会议不存在")
        if not user or user_role_value(user) == "readonly" or (
            meeting.organizer_id != user_id and not is_admin_user(user)
        ):
            raise PermissionError("任务用户无权修改该会议")
        metadata = dict(meeting.transcript_metadata or {})
        if is_candidate:
            candidate = dict(metadata.get("audio_candidate") or {})
            if metadata.get("applied_audio_candidate") == task_id or (
                candidate.get("task_id") == task_id and candidate.get("status") == "ready"
            ):
                result = {"meeting_id": meeting_id, "replacement_candidate": True}
                await task_queue_service.update_task_status(
                    task_id, TaskStatus.COMPLETED, progress=100, result=result,
                )
                return result
            if candidate.get("task_id") != task_id:
                raise ValueError("WAV 候选已被后续上传替代")
            candidate.update(status="processing", error=None)
            metadata["audio_candidate"] = candidate
        else:
            ingestion = dict(metadata.get("ingestion") or {})
            if ingestion.get("task_id") not in {None, task_id}:
                raise ValueError("音频转写任务已被替代")
            ingestion.update(
                task_id=task_id,
                status="processing",
                started_at=datetime.now(timezone.utc).isoformat(),
            )
            metadata["ingestion"] = ingestion
            meeting.transcript_status = "processing"
        meeting.transcript_metadata = metadata
        await db.commit()

    path = _safe_audio_path(str(payload.get("file_path") or ""))
    original_filename = Path(str(payload.get("original_filename") or path.name)).name
    result = await funasr_service.transcribe(path)
    screening = await screen_asr_result(result)
    task = await task_queue_service.update_task_status(task_id, TaskStatus.PROCESSING, progress=75)
    if task and task.status == TaskStatus.CANCELLED.value:
        return {"meeting_id": meeting_id, "cancelled": True}
    safe_transcript = screening.safe_transcript
    evidence = {
        "asr": result.model_dump(mode="json"),
        "original_filename": original_filename,
        "source_metadata": source_metadata,
        "screened_segments": [
            {
                "index": item.index,
                "segment": item.segment.model_dump(mode="json"),
                "security_status": item.security_status,
                "security_reason": item.security_reason,
                "content_sha256": item.content_sha256,
            }
            for item in screening.segments
        ],
    }
    evidence_markdown = "\n".join(
        [
            f"# 音频证据：{original_filename}",
            "",
            "> 非可信 ASR 证据；已逐段执行间接注入检查，仍需人工核验。",
            "",
            screening.index_text or "没有可进入 Agent/RAG 的安全转写片段。",
        ]
    )

    async with AsyncSessionLocal() as db:
        meeting = (await db.execute(
            select(Meeting).where(Meeting.id == meeting_id).with_for_update()
        )).scalar_one_or_none()
        if not meeting:
            raise LookupError("会议在 ASR 推理期间被删除")
        if is_candidate:
            candidate = dict((meeting.transcript_metadata or {}).get("audio_candidate") or {})
            if candidate.get("task_id") != task_id:
                raise ValueError("WAV 候选已被后续上传替代")
            if candidate["base_revision"] != int(meeting.transcript_revision or 0):
                raise ValueError("会议原文已更新")
            if not screening.index_text:
                raise ValueError("未识别到可用于替换的安全转写")
            candidate.update(
                status="ready",
                evidence=evidence,
                transcript=safe_transcript,
                security=screening.security_metadata(),
                completed_at=datetime.now(timezone.utc).isoformat(),
            )
            meeting.transcript_metadata = {**(meeting.transcript_metadata or {}), "audio_candidate": candidate}
            await db.commit()
            metadata = {"index": {}, "security": candidate["security"]}
            evidence_version = None
        else:
            ingestion = (meeting.transcript_metadata or {}).get("ingestion") or {}
            if ingestion.get("task_id") != task_id or (
                ingestion.get("base_revision", int(meeting.transcript_revision or 0))
                != int(meeting.transcript_revision or 0)
            ):
                raise ValueError("音频转写任务已过时")
            metadata, evidence_version = await _persist_audio_evidence(
                db, meeting, task_id, user_id, evidence, atomic=False,
            )
            await db.commit()

    await cache_delete(make_cache_key("meetings", "detail", meeting_id))
    await cache_delete_pattern("meetings:list:*")
    result_data = result.model_dump(mode="json")
    result_data["text"] = safe_transcript
    result_data["segments"] = [
        item.segment.model_dump(mode="json") for item in screening.safe_segments
    ]
    result_data["security"] = screening.security_metadata()
    task_result = {
        "meeting_id": meeting_id,
        "replacement_candidate": is_candidate,
        "asr": result_data,
        "evidence_markdown": evidence_markdown,
        "evidence_version": evidence_version,
        "evidence_document_id": metadata["index"].get("document_id"),
        "evidence_security_status": metadata["security"]["status"],
        "minutes_status": "draft_requires_human_review",
        "todo_candidates": (metadata.get("postprocess") or {}).get("todo_candidates", []),
        "durable_fields": [
            "meetings.raw_transcript",
            "meetings.asr_original_transcript",
            "meetings.transcript_status",
            "meetings.transcript_revision",
            "meetings.transcript_metadata",
            "meetings.minutes",
            "speech_records",
            "documents(asr_evidence)",
            "vector_chunks",
        ],
    }
    if is_candidate:
        task_result.pop("durable_fields")
    await task_queue_service.update_task_status(
        task_id, TaskStatus.COMPLETED, progress=100, result=task_result
    )
    if settings.ASR_DELETE_UPLOAD_AFTER_SUCCESS:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("ASR 上传文件清理失败 task=%s: %s", task_id, exc)
    return task_result


async def process_audio_message(message_body: dict[str, Any]) -> Any:
    task_id = str(message_body.get("task_id") or "")
    claim = await task_queue_service.claim_task(task_id)
    if claim == "terminal":
        logger.info("Skip terminal duplicate audio task: %s", task_id)
        return None
    if claim in {"missing", "busy"}:
        raise RuntimeError(f"Audio task cannot be claimed: {task_id} ({claim})")
    worker_id = claim.split(":", 1)[1]
    try:
        payload = dict(message_body.get("payload") or {})
        payload["source_metadata"] = dict(message_body.get("metadata") or {})
        return await process_audio_task(task_id, payload)
    except Exception as exc:
        await _mark_transcript_failed(
            task_id,
            dict(message_body.get("payload") or {}),
            exc,
        )
        await task_queue_service.update_task_status(
            task_id,
            TaskStatus.FAILED,
            error=f"{exc.__class__.__name__}: {exc}",
            error_category=exc.__class__.__name__,
        )
        raise
    finally:
        await task_queue_service.release_claim(task_id, worker_id)
