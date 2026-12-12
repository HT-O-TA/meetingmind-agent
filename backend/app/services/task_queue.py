"""Redis 任务状态 + RabbitMQ 发布、幂等和消费声明。"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from app.core.cache_init import get_redis
from app.core.config import settings
from app.core.middleware import current_request_id
from app.core import tracing
from app.core.rabbitmq import rabbitmq_manager

logger = logging.getLogger(__name__)


class TaskStatus(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    RETRYING = "retrying"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    DEAD_LETTER = "dead_letter"
    PUBLISH_FAILED = "publish_failed"


class TaskType(str, Enum):
    DOCUMENT_PROCESS = "document_process"
    VECTOR_EMBED = "vector_embed"
    AUDIO_TRANSCRIBE = "audio_transcribe"


@dataclass
class TaskInfo:
    task_id: str
    task_type: str
    status: str
    progress: int = 0
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""
    metadata: Optional[Dict[str, Any]] = None
    user_id: Optional[int] = None
    idempotency_key: Optional[str] = None
    attempt_count: int = 0
    max_attempts: int = 1
    error_category: Optional[str] = None
    published_at: Optional[str] = None
    payload: Optional[Dict[str, Any]] = None
    request_id: Optional[str] = None
    origin_trace: Optional[Dict[str, str]] = None

    @property
    def document_id(self) -> Optional[int]:
        payload = self.payload or {}
        result = self.result or {}
        for value in (payload.get("document_id"), result.get("document_id"), result.get("evidence_document_id")):
            if type(value) is int and value > 0:
                return value
            if isinstance(value, str) and value.isascii() and value.isdecimal() and 0 < len(value) <= 19:
                return int(value)
        return None


TERMINAL_STATUSES = {
    TaskStatus.COMPLETED.value,
    TaskStatus.CANCELLED.value,
    TaskStatus.DEAD_LETTER.value,
    TaskStatus.PUBLISH_FAILED.value,
}

# 允许人工重新发布的终态：broker 未确认，或重试耗尽进入死信。
REPUBLISHABLE_STATUSES = {
    TaskStatus.PUBLISH_FAILED.value,
    TaskStatus.DEAD_LETTER.value,
}


class TaskQueueService:
    def __init__(self, *, redis_client=None, publisher=None) -> None:
        self.redis = redis_client
        self.publisher = publisher or rabbitmq_manager

    async def _get_redis(self):
        if self.redis is None:
            self.redis = get_redis()
        if self.redis is None:
            raise RuntimeError("Redis is not initialized for task queue operations")
        return self.redis

    @staticmethod
    def _get_task_key(task_id: str) -> str:
        return f"task:{task_id}"

    @staticmethod
    def _get_claim_key(task_id: str) -> str:
        return f"task:claim:{task_id}"

    @staticmethod
    def _get_idempotency_key(user_id: Optional[int], task_type: TaskType, key: str) -> str:
        owner = user_id if user_id is not None else "system"
        return f"task:idempotency:{owner}:{task_type.value}:{key}"

    def _get_task_queue(self, task_type: TaskType | str) -> str:
        try:
            normalized = task_type if isinstance(task_type, TaskType) else TaskType(task_type)
        except ValueError as exc:
            raise ValueError(f"未知任务类型: {task_type}") from exc
        return {
            TaskType.DOCUMENT_PROCESS: settings.QUEUE_DOCUMENT_PROCESS,
            TaskType.VECTOR_EMBED: settings.QUEUE_VECTOR_EMBED,
            TaskType.AUDIO_TRANSCRIBE: settings.QUEUE_AUDIO_TRANSCRIBE,
        }[normalized]

    async def _save_task(self, task: TaskInfo) -> None:
        redis = await self._get_redis()
        await redis.set(
            self._get_task_key(task.task_id),
            json.dumps(asdict(task), ensure_ascii=False),
            ex=settings.QUEUE_TASK_RETENTION_SECONDS,
        )

    async def create_task(
        self,
        task_type: TaskType,
        payload: Dict[str, Any],
        metadata: Optional[Dict[str, Any]] = None,
        *,
        user_id: Optional[int] = None,
        idempotency_key: Optional[str] = None,
    ) -> TaskInfo:
        """相同用户、任务类型和幂等键只创建并发布一次。"""
        if idempotency_key and len(idempotency_key) > 128:
            raise ValueError("idempotency_key 长度不能超过 128")

        task_id = str(uuid.uuid4())
        now = datetime.now().isoformat()
        task = TaskInfo(
            task_id=task_id,
            task_type=task_type.value,
            status=TaskStatus.PENDING.value,
            created_at=now,
            updated_at=now,
            metadata=metadata or {},
            user_id=user_id,
            idempotency_key=idempotency_key,
            max_attempts=settings.QUEUE_MAX_RETRIES + 1,
            payload=payload,
            request_id=current_request_id(),
            origin_trace=tracing.inject({}) or None,
        )
        redis = await self._get_redis()
        await self._save_task(task)

        if idempotency_key:
            index_key = self._get_idempotency_key(user_id, task_type, idempotency_key)
            acquired = await redis.set(
                index_key,
                task_id,
                ex=settings.QUEUE_TASK_RETENTION_SECONDS,
                nx=True,
            )
            if not acquired:
                await redis.delete(self._get_task_key(task_id))
                existing_id = await redis.get(index_key)
                if isinstance(existing_id, bytes):
                    existing_id = existing_id.decode("utf-8")
                for _ in range(10):
                    existing = await self.get_task_status(str(existing_id)) if existing_id else None
                    if existing:
                        if existing.status == TaskStatus.PUBLISH_FAILED.value:
                            return await self.republish_task(existing.task_id)
                        return existing
                    await asyncio.sleep(0.01)
                raise RuntimeError("幂等索引存在但任务状态不可用")

        message = {
            "task_id": task_id,
            "task_type": task_type.value,
            "payload": payload,
            "metadata": metadata or {},
            "user_id": user_id,
            "created_at": now,
            "request_id": task.request_id,
        }
        # 必须在 publish 前保存发布意图。Broker confirm 返回后消费者可能已经
        # 完成任务；此时再写入当前这个旧的 pending 对象会把 completed 覆盖掉。
        task.published_at = datetime.now().isoformat()
        await self._save_task(task)
        try:
            await self.publisher.publish_message(
                queue_name=self._get_task_queue(task_type),
                message_body=message,
                headers={
                    "task_id": task_id,
                    "idempotency_key": idempotency_key or task_id,
                },
            )
        except Exception as exc:
            latest = await self.get_task_status(task_id)
            # confirm 异常存在“消息实际已被消费”的不确定窗口；不覆盖消费者状态。
            if latest and latest.status != TaskStatus.PENDING.value:
                return latest
            task = latest or task
            task.status = TaskStatus.PUBLISH_FAILED.value
            task.error_category = "publish_failed"
            task.error = f"{exc.__class__.__name__}: {exc}"[:2000]
            task.published_at = None
            task.updated_at = datetime.now().isoformat()
            await self._save_task(task)
            logger.error("Task publish failed task_id=%s request_id=%s: %s", task_id, task.request_id, exc)
            return task

        logger.info("Task published task_id=%s request_id=%s type=%s", task_id, task.request_id, task_type.value)
        return await self.get_task_status(task_id) or task

    @tracing.traced("rabbitmq.manual_republish")
    async def republish_task(
        self,
        task_id: str,
        user_id: Optional[int] = None,
    ) -> TaskInfo:
        """重发同一 task_id：publish_failed（broker 未确认）或 dead_letter（死信人工恢复）。

        死信任务是终态，worker claim 会直接跳过；这里先把状态改回 pending 再发布，
        原 .dead 队列中的副本保留作审计，消费者按 task_id 状态去重，不会重复执行。
        """
        task = await self.get_task_status(task_id, user_id)
        if task:
            tracing.link(task.origin_trace)
        if not task:
            raise LookupError("Task not found")
        if task.status not in REPUBLISHABLE_STATUSES:
            raise ValueError("只有 publish_failed 或 dead_letter 任务允许重新发布")
        if task.status == TaskStatus.DEAD_LETTER.value:
            task.metadata = {
                **(task.metadata or {}),
                "redrive_count": int((task.metadata or {}).get("redrive_count", 0)) + 1,
                "last_dead_letter_error": task.error,
            }
            task.attempt_count = 0
        message = {
            "task_id": task.task_id,
            "task_type": task.task_type,
            "payload": task.payload or {},
            "metadata": task.metadata or {},
            "user_id": task.user_id,
            "created_at": task.created_at,
            "request_id": task.request_id,
        }
        task.status = TaskStatus.PENDING.value
        task.error = None
        task.error_category = None
        task.published_at = datetime.now().isoformat()
        task.updated_at = task.published_at
        await self._save_task(task)
        try:
            await self.publisher.publish_message(
                queue_name=self._get_task_queue(task.task_type),
                message_body=message,
                headers={
                    "task_id": task.task_id,
                    "idempotency_key": task.idempotency_key or task.task_id,
                },
            )
        except Exception as exc:
            latest = await self.get_task_status(task.task_id)
            if latest and latest.status != TaskStatus.PENDING.value:
                return latest
            task = latest or task
            task.status = TaskStatus.PUBLISH_FAILED.value
            task.error = f"{exc.__class__.__name__}: {exc}"[:2000]
            task.error_category = "publish_failed"
            task.published_at = None
            task.updated_at = datetime.now().isoformat()
            await self._save_task(task)
            logger.error("Task republish failed task_id=%s request_id=%s", task.task_id, task.request_id)
            return task
        logger.info("Task republished task_id=%s request_id=%s", task.task_id, task.request_id)
        return await self.get_task_status(task.task_id) or task

    async def get_task_status(
        self,
        task_id: str,
        user_id: Optional[int] = None,
    ) -> Optional[TaskInfo]:
        redis = await self._get_redis()
        raw = await redis.get(self._get_task_key(task_id))
        if not raw:
            return None
        task = TaskInfo(**json.loads(raw))
        if user_id is not None and task.user_id != user_id:
            return None
        return task

    async def update_task_status(
        self,
        task_id: str,
        status: TaskStatus,
        progress: Optional[int] = None,
        result: Optional[Dict[str, Any]] = None,
        error: Optional[str] = None,
        error_category: Optional[str] = None,
    ) -> Optional[TaskInfo]:
        task = await self.get_task_status(task_id)
        if not task:
            logger.warning("Task not found: %s", task_id)
            return None
        if task.status in TERMINAL_STATUSES and task.status != status.value:
            logger.warning(
                "Ignored terminal task transition task=%s from=%s to=%s",
                task_id,
                task.status,
                status.value,
            )
            return task

        task.status = status.value
        task.updated_at = datetime.now().isoformat()
        if progress is not None:
            task.progress = max(0, min(100, progress))
        if result is not None:
            task.result = result
        if error is not None:
            task.error = error[:2000]
        if error_category is not None:
            task.error_category = error_category
        await self._save_task(task)
        return task

    async def cancel_task(self, task_id: str, user_id: Optional[int] = None) -> bool:
        if not await self.get_task_status(task_id, user_id):
            return False
        return await self.update_task_status(task_id, TaskStatus.CANCELLED) is not None

    async def list_tasks(
        self,
        task_type: Optional[TaskType] = None,
        status: Optional[TaskStatus] = None,
        limit: int = 100,
        user_id: Optional[int] = None,
    ) -> List[TaskInfo]:
        tasks = await self._matching_tasks(task_type, status, user_id)
        return tasks[:limit]

    async def list_document_tasks(
        self, document_id: int, *, task_type: Optional[TaskType], status: Optional[TaskStatus],
        limit: int, offset: int, user_id: int,
    ) -> tuple[List[TaskInfo], int]:
        return await self.list_task_page(
            task_type=task_type, status=status, user_id=user_id, limit=limit,
            offset=offset, document_id=document_id,
        )

    async def list_task_page(
        self, *, task_type: Optional[TaskType], status: Optional[TaskStatus],
        user_id: int, limit: int, offset: int, document_id: Optional[int] = None,
    ) -> tuple[List[TaskInfo], int]:
        tasks = await self._matching_tasks(task_type, status, user_id, document_id)
        return tasks[offset:offset + limit], len(tasks)

    async def has_active_document_processing(self, document_id: int) -> bool:
        active_types = {TaskType.DOCUMENT_PROCESS.value, TaskType.VECTOR_EMBED.value}
        active_statuses = {"pending", "processing", "retrying"}
        async for raw in self._iter_task_records():
            if not raw:
                continue
            task = TaskInfo(**json.loads(raw))
            if (task.task_type in active_types and task.status in active_statuses
                    and task.document_id == document_id):
                return True
        return False

    async def _matching_tasks(
        self, task_type: Optional[TaskType], status: Optional[TaskStatus],
        user_id: Optional[int], document_id: Optional[int] = None,
    ) -> List[TaskInfo]:
        tasks: dict[str, TaskInfo] = {}
        async for raw in self._iter_task_records():
            if not raw:
                continue
            task = TaskInfo(**json.loads(raw))
            if user_id is not None and task.user_id != user_id:
                continue
            if task_type and task.task_type != task_type.value:
                continue
            if status and task.status != status.value:
                continue
            if document_id is not None and task.document_id != document_id:
                continue
            tasks[task.task_id] = task
        return sorted(tasks.values(), key=lambda item: (item.created_at, item.task_id), reverse=True)

    async def _iter_task_records(self):
        redis = await self._get_redis()
        batch_size = 200
        keys = []
        async for key in redis.scan_iter(match="task:*", count=batch_size):
            key_text = key.decode("utf-8") if isinstance(key, bytes) else str(key)
            if key_text.startswith(("task:claim:", "task:idempotency:")):
                continue
            keys.append(key)
            if len(keys) >= batch_size:
                for raw in await redis.mget(keys):
                    yield raw
                keys.clear()
        if keys:
            for raw in await redis.mget(keys):
                yield raw

    async def delete_task(self, task_id: str, user_id: Optional[int] = None) -> bool:
        task = await self.get_task_status(task_id, user_id)
        if not task:
            return False
        redis = await self._get_redis()
        deleted = await redis.delete(self._get_task_key(task_id))
        if task.idempotency_key:
            await redis.delete(
                self._get_idempotency_key(
                    task.user_id,
                    TaskType(task.task_type),
                    task.idempotency_key,
                )
            )
        return bool(deleted)

    async def claim_task(self, task_id: str, worker_id: Optional[str] = None) -> str:
        """返回 claimed:<worker_id>、busy、terminal 或 missing。"""
        task = await self.get_task_status(task_id)
        if not task:
            return "missing"
        if task.status in TERMINAL_STATUSES:
            return "terminal"

        worker_id = worker_id or str(uuid.uuid4())
        redis = await self._get_redis()
        acquired = await redis.set(
            self._get_claim_key(task_id),
            worker_id,
            ex=settings.QUEUE_CLAIM_TTL_SECONDS,
            nx=True,
        )
        if not acquired:
            return "busy"

        latest = await self.get_task_status(task_id)
        if not latest or latest.status in TERMINAL_STATUSES:
            await self.release_claim(task_id, worker_id)
            return "terminal" if latest else "missing"
        latest.status = TaskStatus.PROCESSING.value
        latest.attempt_count += 1
        latest.updated_at = datetime.now().isoformat()
        await self._save_task(latest)
        return f"claimed:{worker_id}"

    async def renew_claim(self, task_id: str, worker_id: str) -> bool:
        redis = await self._get_redis()
        return bool(await redis.eval(
            "if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end "
            "return redis.call('EXPIRE', KEYS[1], ARGV[2])",
            1, self._get_claim_key(task_id), worker_id, settings.QUEUE_CLAIM_TTL_SECONDS,
        ))

    async def release_claim(self, task_id: str, worker_id: str) -> None:
        redis = await self._get_redis()
        await redis.eval(
            "if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end "
            "return redis.call('DEL', KEYS[1])",
            1, self._get_claim_key(task_id), worker_id,
        )

    async def record_delivery_failure(
        self,
        body: Dict[str, Any],
        retry_count: int,
        error: str,
        dead_lettered: bool,
    ) -> None:
        task_id = body.get("task_id")
        task = await self.get_task_status(task_id) if task_id else None
        if not task or task.status == TaskStatus.CANCELLED.value:
            return
        task.status = (
            TaskStatus.DEAD_LETTER.value
            if dead_lettered
            else TaskStatus.RETRYING.value
        )
        task.error_category = error.split(":", 1)[0] if error else "worker_error"
        task.error = error[:2000]
        task.updated_at = datetime.now().isoformat()
        task.attempt_count = max(
            task.attempt_count,
            retry_count + (1 if dead_lettered else 0),
        )
        await self._save_task(task)


task_queue_service = TaskQueueService()


async def create_document_process_task(
    document_id: int,
    file_path: str,
    user_id: Optional[int] = None,
    metadata: Optional[Dict[str, Any]] = None,
    idempotency_key: Optional[str] = None,
) -> TaskInfo:
    return await task_queue_service.create_task(
        TaskType.DOCUMENT_PROCESS,
        {"document_id": document_id, "file_path": file_path, "user_id": user_id},
        metadata,
        user_id=user_id,
        idempotency_key=idempotency_key,
    )


async def create_vector_embed_task(
    document_id: int,
    chunk_ids: List[int],
    metadata: Optional[Dict[str, Any]] = None,
    *,
    user_id: Optional[int] = None,
    idempotency_key: Optional[str] = None,
) -> TaskInfo:
    return await task_queue_service.create_task(
        TaskType.VECTOR_EMBED,
        {"document_id": document_id, "chunk_ids": chunk_ids, "user_id": user_id},
        metadata,
        user_id=user_id,
        idempotency_key=idempotency_key,
    )


async def create_audio_transcribe_task(
    meeting_id: int,
    file_path: str,
    original_filename: str,
    user_id: int,
    *,
    metadata: Optional[Dict[str, Any]] = None,
    idempotency_key: Optional[str] = None,
    replacement_candidate: bool = False,
) -> TaskInfo:
    return await task_queue_service.create_task(
        TaskType.AUDIO_TRANSCRIBE,
        {
            "meeting_id": meeting_id,
            "file_path": file_path,
            "original_filename": original_filename,
            "user_id": user_id,
            "replacement_candidate": replacement_candidate,
        },
        metadata,
        user_id=user_id,
        idempotency_key=idempotency_key,
    )
