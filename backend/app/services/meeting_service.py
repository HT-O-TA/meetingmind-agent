from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, select, func, or_, update
from app.models.meeting import Meeting, SpeechRecord
from app.models.document import Document
from app.models.todo import TodoItem
from app.models.vector import VectorChunk
from app.schemas.meeting import MeetingCreate, MeetingUpdate, SpeechRecordCreate
from app.core.exceptions import AppException
from app.core.cache import cache_get, cache_set, cache_delete, cache_delete_pattern
from app.utils.cache_utils import make_cache_key, hash_params
from app.core.security import is_admin_user, require_write_user
from app.models.user import User
from app.services.asr_evidence_service import (
    apply_human_correction_metadata,
    format_index_text,
    text_sha256,
)
from app.services.document_service import DocumentService
from app.services.prompt_injection_guard import get_prompt_injection_guard
import math


class MeetingService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, meeting_id: int, *, lock: bool = False) -> Meeting:
        query = select(Meeting).where(Meeting.id == meeting_id)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        result = await self.db.execute(query)
        meeting = result.scalar_one_or_none()
        if not meeting:
            raise AppException("会议不存在", 404)
        return meeting

    async def get_for_user(
        self, meeting_id: int, user: User, *, write: bool = False, lock: bool = False
    ) -> Meeting:
        meeting = await self.get_by_id(meeting_id, lock=lock)
        if write:
            require_write_user(user)
            allowed = is_admin_user(user) or meeting.organizer_id == user.id
        else:
            same_department = bool(user.department) and meeting.department == user.department
            allowed = is_admin_user(user) or meeting.organizer_id == user.id or same_department
        if not allowed:
            raise AppException("无权访问该会议", 403)
        return meeting

    async def list_meetings(
        self,
        page: int = 1,
        page_size: int = 20,
        status: str | None = None,
        keyword: str | None = None,
        department: str | None = None,
        meeting_type: str | None = None,
        current_user: User | None = None,
        editable_only: bool = False,
    ):
        if current_user is None:
            raise AppException("需要登录后访问会议", 401)
        if editable_only:
            require_write_user(current_user)
        # 有关键词搜索时不走缓存
        if not keyword:
            h = hash_params(page=page, page_size=page_size, status=status,
                            department=department, meeting_type=meeting_type,
                            user_id=current_user.id, user_role=str(current_user.role),
                            user_department=current_user.department, editable_only=editable_only)
            cache_key = make_cache_key("meetings", "list", h)
            cached = await cache_get(cache_key)
            if cached is not None:
                return cached["items"], cached["total"], cached["total_pages"]
        else:
            cache_key = None

        query = select(Meeting)
        if not is_admin_user(current_user):
            access_rules = [Meeting.organizer_id == current_user.id]
            if current_user.department and not editable_only:
                access_rules.append(
                    and_(Meeting.department.is_not(None), Meeting.department == current_user.department)
                )
            query = query.where(or_(*access_rules))
        if status:
            query = query.where(Meeting.status == status)
        if keyword:
            query = query.where(
                or_(
                    Meeting.title.ilike(f"%{keyword}%"),
                    Meeting.description.ilike(f"%{keyword}%"),
                )
            )
        if department:
            query = query.where(Meeting.department == department)
        if meeting_type:
            query = query.where(Meeting.meeting_type == meeting_type)

        total = (await self.db.execute(select(func.count()).select_from(query.subquery()))).scalar()
        query = query.order_by(Meeting.created_at.desc(), Meeting.id.desc()).offset((page - 1) * page_size).limit(page_size)
        meetings = (await self.db.execute(query)).scalars().all()
        total_pages = math.ceil(total / page_size) if total else 0

        if cache_key:
            from app.schemas.meeting import MeetingOut
            await cache_set(cache_key, {
                "items": [MeetingOut.model_validate(m).model_dump(mode="json") for m in meetings],
                "total": total,
                "total_pages": total_pages,
            }, ttl=60)

        return meetings, total, total_pages

    async def _invalidate_meeting(self, meeting_id: int):
        await cache_delete(make_cache_key("meetings", "detail", meeting_id))
        await cache_delete_pattern("meetings:list:*")

    async def create(self, data: MeetingCreate, organizer_id: int | None = None) -> Meeting:
        meeting = Meeting(**data.model_dump(), organizer_id=organizer_id)
        if meeting.start_time and meeting.end_time:
            delta = meeting.end_time - meeting.start_time
            meeting.duration_minutes = int(delta.total_seconds() / 60)
        self.db.add(meeting)
        await self.db.flush()
        document = None
        if (meeting.raw_transcript or "").strip():
            document = await self._stage_manual_transcript(meeting)
        await self.db.commit()
        if document:
            await self._queue_manual_transcript(meeting.id, document.id, organizer_id)
        await self.db.refresh(meeting)
        await self._invalidate_meeting(meeting.id)
        return meeting

    async def _retire_manual_transcripts(self, meeting_id: int) -> None:
        await self.db.execute(
            update(Document)
            .where(
                Document.meeting_id == meeting_id,
                Document.filename == f"meeting_{meeting_id}_transcript.txt",
                Document.deleted_at.is_(None),
            )
            .values(deleted_at=func.now(), is_public=False)
        )

    async def _stage_manual_transcript(self, meeting: Meeting, *, increment_revision: bool = True) -> Document | None:
        content = (meeting.raw_transcript or "").strip()
        if content and (await get_prompt_injection_guard().check(content, llm_service=None)).should_block:
            raise AppException("会议原文命中间接注入规则，请核对后再提交", 422)
        await self._retire_manual_transcripts(meeting.id)
        if increment_revision:
            meeting.transcript_revision = int(meeting.transcript_revision or 0) + 1
        metadata = dict(meeting.transcript_metadata or {})
        document = None
        if content:
            document = Document(
                meeting_id=meeting.id,
                uploader_id=meeting.organizer_id,
                filename=f"meeting_{meeting.id}_transcript.txt",
                original_filename=f"{meeting.title[:250]}.txt",
                file_path="",
                file_size=len(content.encode("utf-8")),
                file_type="txt",
                content=content,
                status="parsed",
                department=meeting.department,
                is_public=False,
            )
            self.db.add(document)
            await self.db.flush()
        metadata.update({
            "source_type": "manual_transcript",
            "index": {
                "status": "pending" if document else "not_created",
                "document_id": document.id if document else None,
            },
        })
        meeting.transcript_metadata = metadata
        return document

    async def _queue_manual_transcript(
        self, meeting_id: int, document_id: int, user_id: int | None
    ) -> None:
        from app.core.logger import app_logger
        from app.services.task_queue import create_document_process_task

        index = {"document_id": document_id, "status": "failed"}
        try:
            task = await create_document_process_task(
                document_id=document_id,
                file_path="",
                user_id=user_id,
                idempotency_key=f"meeting:{meeting_id}:transcript:{document_id}",
            )
            index.update(task_id=task.task_id, status=task.status)
        except Exception:
            app_logger.exception("会议 %s 自动触发切片入库失败", meeting_id)

        meeting = await self.get_by_id(meeting_id, lock=True)
        metadata = dict(meeting.transcript_metadata or {})
        if (metadata.get("index") or {}).get("document_id") == document_id:
            metadata["index"] = index
            meeting.transcript_metadata = metadata
        await self.db.commit()

    async def transcript_index(self, meeting_id: int, user: User) -> dict:
        from app.services.task_queue import task_queue_service

        meeting = await self.get_for_user(meeting_id, user)
        index = dict((meeting.transcript_metadata or {}).get("index") or {})
        if not index:
            if not meeting.raw_transcript:
                return {"status": "not_created"}
            legacy_doc_id = await self.db.scalar(
                select(Document.id)
                .where(
                    Document.meeting_id == meeting_id,
                    Document.filename == f"meeting_{meeting_id}_transcript.txt",
                    Document.deleted_at.is_(None),
                )
                .order_by(Document.id.desc())
                .limit(1)
            )
            if legacy_doc_id:
                chunk_count = await self._live_chunk_count(legacy_doc_id)
                if chunk_count:
                    return {"status": "indexed", "document_id": legacy_doc_id, "chunk_count": chunk_count}
            return {"status": "untracked"}
        task_id = index.get("task_id")
        if not task_id:
            return index
        try:
            task = await task_queue_service.get_task_status(task_id)
            if task and task.status == "completed":
                vector_id = (task.result or {}).get("vector_task_id")
                if vector_id:
                    vector_task = await task_queue_service.get_task_status(vector_id)
                    if vector_task and vector_task.document_id == index.get("document_id"):
                        task = vector_task
                        index["task_id"] = vector_task.task_id
        except Exception:
            task = None
        if task:
            index.update(status=task.status, progress=task.progress)
            if task.status == "completed":
                result = task.result or {}
                index.update(status="indexed", chunk_count=result.get("chunks_created", result.get("embedded_chunks")))
        else:
            count = await self._live_chunk_count(index["document_id"])
            index.update(status="indexed" if count else "unavailable", chunk_count=count)
        return index

    async def retry_transcript_index(self, meeting_id: int, user: User) -> dict:
        from app.services.task_queue import (
            REPUBLISHABLE_STATUSES, create_document_process_task, create_vector_embed_task, task_queue_service,
        )

        meeting = await self.get_for_user(meeting_id, user, write=True, lock=True)
        if not (meeting.raw_transcript or "").strip() or meeting.transcript_status in {"pending", "processing"}:
            raise AppException("缺少可用于重建的会议原文，请先补充原文或等待转写", 409)
        metadata = dict(meeting.transcript_metadata or {})
        index = dict(metadata.get("index") or {})
        is_asr = bool(meeting.asr_original_transcript or metadata.get("task_id"))
        document = await self.db.scalar(select(Document).where(
            Document.id == index.get("document_id"),
            Document.meeting_id == meeting_id,
            Document.deleted_at.is_(None),
            Document.file_type == "asr_evidence" if is_asr else
            Document.filename == f"meeting_{meeting_id}_transcript.txt",
        ))
        if is_asr and (document is None or not document.content or index.get("status") == "not_created"):
            raise AppException("缺少可索引的安全转写证据，请在会议详情修订或重新转写", 409)
        if not is_asr and (document is None or document.content != meeting.raw_transcript.strip()):
            if not index and (state := await self.transcript_index(meeting_id, user))["status"] == "indexed":
                return state
            document = await self._stage_manual_transcript(meeting, increment_revision=False)
            await self.db.commit()
            meeting = await self.get_for_user(meeting_id, user, write=True, lock=True)
            metadata = dict(meeting.transcript_metadata or {})
            index = dict(metadata.get("index") or {})
            if index.get("document_id") != document.id:
                raise AppException("会议原文已修改，请刷新后重试", 409)

        document_id = document.id
        state = await self.transcript_index(meeting_id, user)
        if state["status"] in {"indexed", "processing", "queued", "retrying"} or (
            state["status"] == "pending" and state.get("task_id")
        ):
            return state
        try:
            if await task_queue_service.has_active_document_processing(document_id):
                raise AppException("原文已有任务正在处理", 409)
            task_id = state.get("task_id")
            previous = await task_queue_service.get_task_status(task_id) if task_id else None
            if previous and previous.document_id != document_id:
                previous = None
            dedup_key = f"meeting:{meeting_id}:transcript:{document_id}"
            if task_id:
                dedup_key += f":retry:{task_id}"
            owner_id = meeting.organizer_id or user.id
            if previous and previous.status in REPUBLISHABLE_STATUSES:
                task = await task_queue_service.republish_task(previous.task_id)
            elif previous and previous.task_type == "vector_embed":
                chunk_ids = await DocumentService(self.db).get_vector_chunk_ids(document_id)
                if not chunk_ids:
                    raise AppException("原文分块已失效，请重新保存原文后再试", 409)
                task = await create_vector_embed_task(
                    document_id, chunk_ids, user_id=owner_id, idempotency_key=dedup_key,
                )
            else:
                task = await create_document_process_task(
                    document_id, document.file_path or "", owner_id, idempotency_key=dedup_key,
                )
        except AppException:
            raise
        except Exception as error:
            raise AppException("暂时无法提交原文索引任务，请检查队列后重试", 503) from error
        index.update(task_id=task.task_id, document_id=document_id, status=task.status)
        metadata["index"] = index
        meeting.transcript_metadata = metadata
        await self.db.commit()
        await self._invalidate_meeting(meeting_id)
        return await self.transcript_index(meeting_id, user)

    async def _live_chunk_count(self, document_id: int) -> int:
        return (await self.db.scalar(
            select(func.count(VectorChunk.id)).where(
                VectorChunk.document_id == document_id,
                VectorChunk.deleted_at.is_(None),
            )
        )) or 0

    async def update(self, meeting_id: int, data: MeetingUpdate, user: User) -> Meeting:
        meeting = await self.get_for_user(meeting_id, user, write=True, lock=True)
        updates = data.model_dump(exclude_none=True)
        if "raw_transcript" in data.model_fields_set and data.raw_transcript is None:
            updates["raw_transcript"] = None
        if "department" in updates and not is_admin_user(user):
            if updates["department"] != meeting.department:
                raise AppException("无权修改会议所属部门", 403)
        department_changed = "department" in updates and updates["department"] != meeting.department
        raw_changed = (
            "raw_transcript" in updates
            and updates["raw_transcript"] != meeting.raw_transcript
        )
        has_asr_evidence = bool(
            meeting.asr_original_transcript
            or (meeting.transcript_metadata or {}).get("task_id")
        )
        if raw_changed and meeting.transcript_status in {"pending", "processing"}:
            raise AppException("音频转写完成后才能修改会议原文", 409)
        if raw_changed and has_asr_evidence:
            check = await get_prompt_injection_guard().check(
                str(updates["raw_transcript"] or ""), llm_service=None
            )
            if check.should_block:
                raise AppException(
                    "修订后的转写命中间接注入规则；请按发言片段核对后再提交",
                    422,
                )

        for field, value in updates.items():
            setattr(meeting, field, value)
        if department_changed:
            document_ids = (await self.db.execute(
                update(Document)
                .where(
                    Document.meeting_id == meeting_id,
                    Document.deleted_at.is_(None),
                    or_(
                        Document.filename == f"meeting_{meeting_id}_transcript.txt",
                        Document.file_type == "asr_evidence",
                    ),
                )
                .values(department=meeting.department)
                .returning(Document.id)
            )).scalars().all()
            if document_ids:
                await self.db.execute(
                    update(VectorChunk).where(VectorChunk.document_id.in_(document_ids))
                    .values(department=meeting.department)
                )
        if meeting.start_time and meeting.end_time:
            delta = meeting.end_time - meeting.start_time
            meeting.duration_minutes = int(delta.total_seconds() / 60)
        document = None
        if raw_changed and not has_asr_evidence:
            document = await self._stage_manual_transcript(meeting)
        if raw_changed and has_asr_evidence:
            await self._retire_manual_transcripts(meeting_id)
            # 完整文本修订不再假装保留原句级对齐；旧 ASR 片段留作审计但不参与当前证据。
            await self.db.execute(
                update(SpeechRecord)
                .where(
                    SpeechRecord.meeting_id == meeting_id,
                    SpeechRecord.source_type.in_(["asr", "asr_corrected"]),
                )
                .values(source_type="asr_superseded")
            )
            await self._rebuild_corrected_asr_evidence(
                meeting,
                user,
                corrected_text=str(meeting.raw_transcript or ""),
                index_text=str(meeting.raw_transcript or ""),
                reason="full_transcript_correction",
            )
        else:
            await self.db.commit()
            if document:
                await self._queue_manual_transcript(meeting_id, document.id, meeting.organizer_id)
        await self.db.refresh(meeting)
        await self._invalidate_meeting(meeting_id)
        return meeting

    async def _rebuild_corrected_asr_evidence(
        self,
        meeting: Meeting,
        user: User,
        *,
        corrected_text: str,
        index_text: str,
        reason: str,
    ) -> None:
        """修订后递增证据版本，先失效旧块，再重建当前安全证据。"""
        revision = int(meeting.transcript_revision or 0) + 1
        metadata = apply_human_correction_metadata(
            meeting.transcript_metadata,
            corrected_text=corrected_text,
            revision=revision,
            user_id=getattr(user, "id", None),
            reason=reason,
        )
        # PostgreSQL also filters deleted chunks when reauthorizing cached search results.
        document_ids = select(Document.id).where(
            Document.meeting_id == meeting.id,
            Document.file_type == "asr_evidence",
            Document.deleted_at.is_(None),
        )
        await self.db.execute(
            update(VectorChunk).where(VectorChunk.document_id.in_(document_ids))
            .values(deleted_at=func.now())
        )
        meeting.raw_transcript = corrected_text or None
        meeting.transcript_revision = revision
        meeting.transcript_status = "completed"
        meeting.transcript_metadata = metadata
        await self.db.commit()

        document_service = DocumentService(self.db)
        index_text = index_text.strip()
        if index_text:
            document = await document_service.upsert_asr_evidence_document(
                meeting_id=meeting.id,
                uploader_id=int(meeting.organizer_id or getattr(user, "id", 0)),
                department=meeting.department,
                original_filename=str(metadata.get("source_filename") or "meeting.wav"),
                content=index_text,
                task_id=str(metadata.get("task_id") or f"manual-revision-{revision}"),
                evidence_version=revision,
                audio_sha256=str(metadata.get("audio_sha256") or "unknown"),
            )
            chunks = await document_service.get_vector_chunks(document.id)
            metadata["index"] = {
                "status": "indexed" if chunks else "rebuild_required",
                "document_id": document.id,
                "indexed_revision": revision if chunks else None,
                "chunk_count": len(chunks),
                "reason": None if chunks else "no_vector_chunks_created",
            }
        else:
            await document_service.invalidate_asr_evidence_document(
                meeting.id, "human_correction_empty"
            )
            metadata["index"] = {
                "status": "not_created",
                "document_id": (metadata.get("index") or {}).get("document_id"),
                "indexed_revision": None,
                "chunk_count": 0,
                "reason": "human_correction_empty",
            }
        meeting.transcript_metadata = metadata
        await self.db.commit()

    async def delete(self, meeting_id: int, user: User):
        meeting = await self.get_for_user(meeting_id, user, write=True, lock=True)
        await self._retire_manual_transcripts(meeting_id)
        await self.db.delete(meeting)
        await self.db.commit()
        await self._invalidate_meeting(meeting_id)

    async def update_meeting_status(self, meeting_id: int, status: str, user: User) -> Meeting:
        meeting = await self.get_for_user(meeting_id, user, write=True)
        meeting.status = status
        await self.db.commit()
        await self.db.refresh(meeting)
        await self._invalidate_meeting(meeting_id)
        return meeting

    # ---- 发言记录 ----

    async def list_speeches(self, meeting_id: int, user: User):
        await self.get_for_user(meeting_id, user)
        result = await self.db.execute(
            select(SpeechRecord)
            .where(
                SpeechRecord.meeting_id == meeting_id,
                or_(
                    SpeechRecord.source_type.is_(None),
                    SpeechRecord.source_type != "asr_superseded",
                ),
            )
            .order_by(SpeechRecord.sequence, SpeechRecord.id)
        )
        return result.scalars().all()

    async def create_speech(self, meeting_id: int, data: SpeechRecordCreate, user: User) -> SpeechRecord:
        await self.get_for_user(meeting_id, user, write=True, lock=True)
        speech = SpeechRecord(**data.model_dump(), meeting_id=meeting_id)
        self.db.add(speech)
        await self.db.commit()
        await self.db.refresh(speech)
        await cache_delete(make_cache_key("meetings", "detail", meeting_id))
        return speech

    async def bulk_create_speeches(
        self, meeting_id: int, speeches: list[SpeechRecordCreate], user: User
    ) -> list[SpeechRecord]:
        await self.get_for_user(meeting_id, user, write=True, lock=True)
        records = [SpeechRecord(**s.model_dump(), meeting_id=meeting_id) for s in speeches]
        self.db.add_all(records)
        await self.db.commit()
        for r in records:
            await self.db.refresh(r)
        await cache_delete(make_cache_key("meetings", "detail", meeting_id))
        return records

    async def get_speech(self, speech_id: int) -> SpeechRecord:
        result = await self.db.execute(select(SpeechRecord).where(SpeechRecord.id == speech_id))
        speech = result.scalar_one_or_none()
        if not speech:
            raise AppException("发言记录不存在", 404)
        return speech

    async def update_speech(self, meeting_id: int, speech_id: int, data, user: User):
        meeting = await self.get_for_user(meeting_id, user, write=True, lock=True)
        speech = await self.get_speech(speech_id)
        if speech.meeting_id != meeting_id:
            raise AppException("发言记录不属于该会议", 404)
        was_asr = speech.source_type in {"asr", "asr_corrected"}
        for field, value in data.model_dump(exclude_none=True).items():
            setattr(speech, field, value)
        if was_asr:
            check = await get_prompt_injection_guard().check(
                str(speech.content or ""), llm_service=None
            )
            speech.source_type = "asr_corrected"
            speech.content_sha256 = text_sha256(speech.content)
            speech.security_status = "quarantined" if check.should_block else (
                "warning" if check.should_warn else "passed"
            )
            speech.security_reason = (
                check.injection_type.value if check.injection_type else None
            )
        await self.db.commit()
        await self.db.refresh(speech)
        meeting_id = speech.meeting_id
        if was_asr:
            result = await self.db.execute(
                select(SpeechRecord)
                .where(
                    SpeechRecord.meeting_id == meeting_id,
                    SpeechRecord.source_type.in_(["asr", "asr_corrected"]),
                    or_(
                        SpeechRecord.security_status.is_(None),
                        SpeechRecord.security_status != "quarantined",
                    ),
                )
                .order_by(SpeechRecord.sequence, SpeechRecord.id)
            )
            safe_records = list(result.scalars().all())
            await self._rebuild_corrected_asr_evidence(
                meeting,
                user,
                corrected_text="\n".join(record.content for record in safe_records).strip(),
                index_text=format_index_text(safe_records),
                reason=f"speech_record_corrected:{speech_id}",
            )
        await cache_delete(make_cache_key("meetings", "detail", meeting_id))
        return speech

    async def delete_speech(self, meeting_id: int, speech_id: int, user: User):
        meeting = await self.get_for_user(meeting_id, user, write=True, lock=True)
        result = await self.db.execute(select(SpeechRecord).where(SpeechRecord.id == speech_id))
        speech = result.scalar_one_or_none()
        if not speech or speech.meeting_id != meeting_id:
            raise AppException("发言记录不存在", 404)
        was_asr = speech.source_type in {"asr", "asr_corrected"}
        meeting_id = speech.meeting_id
        await self.db.execute(
            update(TodoItem).where(TodoItem.source_speech_id == speech_id).values(source_speech_id=None)
        )
        await self.db.delete(speech)
        await self.db.commit()
        if was_asr:
            result = await self.db.execute(
                select(SpeechRecord)
                .where(
                    SpeechRecord.meeting_id == meeting_id,
                    SpeechRecord.source_type.in_(["asr", "asr_corrected"]),
                    or_(
                        SpeechRecord.security_status.is_(None),
                        SpeechRecord.security_status != "quarantined",
                    ),
                )
                .order_by(SpeechRecord.sequence, SpeechRecord.id)
            )
            safe_records = list(result.scalars().all())
            await self._rebuild_corrected_asr_evidence(
                meeting,
                user,
                corrected_text="\n".join(record.content for record in safe_records).strip(),
                index_text=format_index_text(safe_records),
                reason=f"speech_record_deleted:{speech_id}",
            )
        await cache_delete(make_cache_key("meetings", "detail", meeting_id))
