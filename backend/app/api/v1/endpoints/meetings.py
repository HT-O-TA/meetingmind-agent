from fastapi import APIRouter, Body, Depends, Query
from fastapi.responses import Response as FileContentResponse
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Annotated, Literal, Optional, List, cast
from urllib.parse import quote
from app.db.database import get_db
from app.services.meeting_service import MeetingService
from app.schemas.meeting import (
    MeetingCreate, MeetingUpdate, MeetingOut,
    MeetingDraftSave, MeetingResultEdit,
    SpeechRecordCreate, SpeechRecordUpdate, SpeechRecordOut,
)
from app.core.response import Response, PageResponse
from app.core.deps import get_current_user
from app.models.user import User
from app.core.security import is_admin_user, require_write_user, user_role_value
from app.core.exceptions import AppException
from app.core.config import settings
from app.core.rate_limiter import user_rate_limit
from app.services.meeting_draft_service import MeetingDraftService
from app.services.meeting_export import export_meeting
from app.services.task_queue import task_queue_service
from app.services.todo_service import TodoService

router = APIRouter()
draft_rate_limit = user_rate_limit(
    "meeting_draft", settings.RATE_LIMIT_RAG_COUNT, settings.RATE_LIMIT_RAG_WINDOW_SECONDS,
)


def meeting_out(meeting, user: User) -> MeetingOut:
    output = MeetingOut.model_validate(meeting)
    output.can_edit = user_role_value(user) != "readonly" and (
        is_admin_user(user) or output.organizer_id == user.id
    )
    if output.transcript_metadata:
        output.transcript_metadata = {
            key: value for key, value in output.transcript_metadata.items()
            if key not in {"draft_receipts", "audio_candidate", "applied_audio_candidate"}
        }
    return output


@router.get("", response_model=PageResponse)
async def list_meetings(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: Optional[str] = None,
    keyword: Optional[str] = None,
    department: Optional[str] = None,
    meeting_type: Optional[str] = None,
    editable_only: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    svc = MeetingService(db)
    meetings, total, total_pages = await svc.list_meetings(
        page, page_size, status, keyword, department, meeting_type, current_user,
        editable_only=editable_only,
    )
    return PageResponse(
        data=[meeting_out(m, current_user) for m in meetings],
        total=total or 0, page=page, page_size=page_size, total_pages=total_pages,
    )


@router.post("", response_model=Response)
async def create_meeting(
    data: MeetingCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_write_user(current_user)
    if not is_admin_user(current_user):
        if data.department is not None and data.department != current_user.department:
            raise AppException("不能为其他部门创建会议", 403)
        data = data.model_copy(update={"department": current_user.department})
    svc = MeetingService(db)
    organizer_id = cast(int, current_user.id) if current_user else None
    meeting = await svc.create(data, organizer_id)
    return Response.created(meeting_out(meeting, current_user))


@router.get("/{meeting_id}", response_model=Response)
async def get_meeting(
    meeting_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    svc = MeetingService(db)
    meeting = await svc.get_for_user(meeting_id, current_user)
    return Response.ok(meeting_out(meeting, current_user))


@router.put("/{meeting_id}", response_model=Response)
async def update_meeting(
    meeting_id: int,
    data: MeetingUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_write_user(current_user)
    svc = MeetingService(db)
    meeting = await svc.update(meeting_id, data, current_user)
    return Response.ok(meeting_out(meeting, current_user))


@router.get("/{meeting_id}/export", response_class=FileContentResponse)
async def download_meeting_export(
    meeting_id: int,
    format: Literal["markdown", "csv"] = "markdown",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    meeting = await MeetingService(db).get_for_user(meeting_id, current_user)
    todos = await TodoService(db).export_rows(meeting_id, current_user) if format == "csv" else []
    extension = "csv" if format == "csv" else "md"
    filename = quote(f"{meeting.title[:80]}-{meeting_id}.{extension}", safe="")
    content = export_meeting(meeting, todos, format)
    return FileContentResponse(
        content=content.encode("utf-8-sig" if format == "csv" else "utf-8"),
        media_type="text/csv" if format == "csv" else "text/markdown",
        headers={
            "Content-Disposition": f'attachment; filename="meeting-{meeting_id}.{extension}"; filename*=UTF-8\'\'{filename}',
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/{meeting_id}/transcript-index", response_model=Response)
async def get_transcript_index(
    meeting_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return Response.ok(await MeetingService(db).transcript_index(meeting_id, current_user))


@router.post("/{meeting_id}/transcript-index/retry", response_model=Response, dependencies=[
    Depends(user_rate_limit("task_create", settings.RATE_LIMIT_TASK_COUNT, settings.RATE_LIMIT_TASK_WINDOW_SECONDS)),
])
async def retry_transcript_index(
    meeting_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return Response.ok(await MeetingService(db).retry_transcript_index(meeting_id, current_user))


@router.get("/{meeting_id}/audio-candidate", response_model=Response)
async def get_audio_candidate(
    meeting_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    meeting = await MeetingService(db).get_for_user(meeting_id, current_user, write=True)
    candidate = (meeting.transcript_metadata or {}).get("audio_candidate")
    if not candidate:
        return Response.ok()

    preview = {
        key: candidate.get(key)
        for key in ("task_id", "status", "source_filename", "base_revision", "transcript", "security")
    }
    if candidate["base_revision"] != int(meeting.transcript_revision or 0):
        preview["status"] = "stale"
    elif candidate["status"] != "ready":
        task = await task_queue_service.get_task_status(candidate["task_id"])
        if task:
            preview["status"] = task.status
        elif candidate["status"] in {"pending", "processing", "retrying"}:
            preview["status"] = "untracked"
    return Response.ok(preview)


@router.post("/{meeting_id}/audio-candidate/{task_id}/apply", response_model=Response)
async def apply_meeting_audio_candidate(
    meeting_id: int,
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.workers.audio_worker import apply_audio_candidate

    meeting = await apply_audio_candidate(db, meeting_id, current_user, task_id)
    return Response.ok(meeting_out(meeting, current_user))


@router.delete("/{meeting_id}/audio-candidate/{task_id}", response_model=Response)
async def discard_meeting_audio_candidate(
    meeting_id: int,
    task_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    meeting = await MeetingService(db).get_for_user(meeting_id, current_user, write=True, lock=True)
    metadata = dict(meeting.transcript_metadata or {})
    candidate = metadata.get("audio_candidate") or {}
    if candidate.get("task_id") != task_id:
        raise AppException("该 WAV 候选已被替换或移除", 409)
    if (candidate.get("status") in {"pending", "processing", "retrying"}
            and candidate.get("base_revision") == int(meeting.transcript_revision or 0)):
        task = await task_queue_service.get_task_status(task_id)
        if task and task.status in {"pending", "processing", "retrying"}:
            raise AppException("WAV 正在转写，请等待完成或取消任务", 409)
    metadata.pop("audio_candidate")
    meeting.transcript_metadata = metadata
    await db.commit()
    return Response.ok()


@router.post("/{meeting_id}/process", response_model=Response, dependencies=[Depends(draft_rate_limit)])
async def generate_meeting_draft(
    meeting_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.services.llm_service import LLMService

    svc = MeetingDraftService(db)
    return Response.ok(await svc.generate(meeting_id, current_user, LLMService()))


@router.post("/{meeting_id}/draft", response_model=Response)
async def save_meeting_draft(
    meeting_id: int,
    draft: MeetingDraftSave,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    meeting = await MeetingDraftService(db).save_draft(meeting_id, current_user, draft)
    return Response.ok(meeting_out(meeting, current_user))


@router.patch("/{meeting_id}/result", response_model=Response)
async def revise_meeting_result(
    meeting_id: int, edit: MeetingResultEdit,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    meeting = await MeetingDraftService(db).revise_result(meeting_id, current_user, edit)
    return Response.ok(meeting_out(meeting, current_user))


@router.patch("/{meeting_id}/status", response_model=Response)
async def update_status(
    meeting_id: int,
    status: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_write_user(current_user)
    allowed = {"draft", "processing", "completed", "archived"}
    if status not in allowed:
        from app.core.exceptions import AppException
        raise AppException(f"无效状态，可选: {', '.join(allowed)}", 400)
    svc = MeetingService(db)
    meeting = await svc.update_meeting_status(meeting_id, status, current_user)
    return Response.ok(meeting_out(meeting, current_user))


@router.delete("/{meeting_id}", response_model=Response)
async def delete_meeting(
    meeting_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_write_user(current_user)
    svc = MeetingService(db)
    await svc.delete(meeting_id, current_user)
    return Response.ok(message="删除成功")


# ---- 发言记录 ----

@router.get("/{meeting_id}/speeches", response_model=Response)
async def list_speeches(
    meeting_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    svc = MeetingService(db)
    speeches = await svc.list_speeches(meeting_id, current_user)
    return Response.ok([SpeechRecordOut.model_validate(s) for s in speeches])


@router.post("/{meeting_id}/speeches", response_model=Response)
async def create_speech(
    meeting_id: int,
    data: SpeechRecordCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_write_user(current_user)
    svc = MeetingService(db)
    speech = await svc.create_speech(meeting_id, data, current_user)
    return Response.created(SpeechRecordOut.model_validate(speech))


@router.post("/{meeting_id}/speeches/bulk", response_model=Response)
async def bulk_create_speeches(
    meeting_id: int,
    data: Annotated[List[SpeechRecordCreate], Body(min_length=1, max_length=200)],
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_write_user(current_user)
    svc = MeetingService(db)
    speeches = await svc.bulk_create_speeches(meeting_id, data, current_user)
    return Response.created([SpeechRecordOut.model_validate(s) for s in speeches])


@router.put("/{meeting_id}/speeches/{speech_id}", response_model=Response)
async def update_speech(
    meeting_id: int,
    speech_id: int,
    data: SpeechRecordUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_write_user(current_user)
    svc = MeetingService(db)
    speech = await svc.update_speech(meeting_id, speech_id, data, current_user)
    return Response.ok(SpeechRecordOut.model_validate(speech))


@router.delete("/{meeting_id}/speeches/{speech_id}", response_model=Response)
async def delete_speech(
    meeting_id: int,
    speech_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_write_user(current_user)
    svc = MeetingService(db)
    await svc.delete_speech(meeting_id, speech_id, current_user)
    return Response.ok(message="删除成功")
