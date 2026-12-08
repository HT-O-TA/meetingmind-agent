import json
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from app.api.v1.endpoints import tasks as task_endpoints
from app.core.exceptions import AppException
from app.core.rabbitmq import RabbitMQManager
from app.core.middleware import bind_task_request_id, current_request_id
from app.services.task_queue import TaskInfo, TaskQueueService, TaskStatus, TaskType


class FakePublisher:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    async def publish_message(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return kwargs["queue_name"]


class CompletingPublisher:
    """模拟 consumer 在 publisher confirm 返回前已经完成任务。"""

    def __init__(self):
        self.service = None

    async def publish_message(self, **kwargs):
        assert self.service is not None
        await self.service.update_task_status(
            kwargs["headers"]["task_id"],
            TaskStatus.COMPLETED,
            progress=100,
        )
        return kwargs["queue_name"]


class FakeIncomingMessage:
    def __init__(self, body, headers=None):
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.headers = headers or {}
        self.acked = 0
        self.nacked = []
        self.rejected = []

    async def ack(self):
        self.acked += 1

    async def nack(self, requeue=False):
        self.nacked.append(requeue)

    async def reject(self, requeue=False):
        self.rejected.append(requeue)


@pytest.mark.asyncio
async def test_create_task_idempotency_publishes_once(fake_redis):
    publisher = FakePublisher()
    service = TaskQueueService(redis_client=fake_redis, publisher=publisher)

    first = await service.create_task(
        TaskType.DOCUMENT_PROCESS,
        {"document_id": 1},
        user_id=7,
        idempotency_key="upload-1",
    )
    second = await service.create_task(
        TaskType.DOCUMENT_PROCESS,
        {"document_id": 1},
        user_id=7,
        idempotency_key="upload-1",
    )

    assert second.task_id == first.task_id
    assert len(publisher.calls) == 1
    assert first.published_at is not None


@pytest.mark.asyncio
async def test_publish_failure_is_visible_in_task_state(fake_redis):
    publisher = FakePublisher(ConnectionError("broker down"))
    service = TaskQueueService(redis_client=fake_redis, publisher=publisher)
    origin = "a" * 32
    with bind_task_request_id(origin):
        task = await service.create_task(TaskType.DOCUMENT_PROCESS, {"document_id": 1}, user_id=7)

    assert task.status == TaskStatus.PUBLISH_FAILED.value
    assert task.error_category == "publish_failed"
    stored = await service.get_task_status(task.task_id, user_id=7)
    assert stored.status == TaskStatus.PUBLISH_FAILED.value

    publisher.error = None
    with bind_task_request_id("b" * 32):
        republished = await service.republish_task(task.task_id, user_id=7)
    assert republished.task_id == task.task_id
    assert republished.status == TaskStatus.PENDING.value
    assert len(publisher.calls) == 2
    assert republished.request_id == origin
    assert [call["message_body"]["request_id"] for call in publisher.calls] == [origin, origin]


@pytest.mark.asyncio
async def test_fast_consumer_completion_is_not_overwritten_by_publisher(fake_redis):
    publisher = CompletingPublisher()
    service = TaskQueueService(redis_client=fake_redis, publisher=publisher)
    publisher.service = service

    task = await service.create_task(
        TaskType.VECTOR_EMBED,
        {"document_id": 1, "chunk_ids": [1]},
        user_id=7,
    )

    assert task.status == TaskStatus.COMPLETED.value
    stored = await service.get_task_status(task.task_id)
    assert stored.status == TaskStatus.COMPLETED.value


@pytest.mark.asyncio
async def test_fast_consumer_completion_is_not_overwritten_on_republish(fake_redis):
    service = TaskQueueService(
        redis_client=fake_redis,
        publisher=FakePublisher(ConnectionError("broker down")),
    )
    failed = await service.create_task(TaskType.VECTOR_EMBED, {}, user_id=7)
    publisher = CompletingPublisher()
    publisher.service = service
    service.publisher = publisher

    task = await service.republish_task(failed.task_id, user_id=7)

    assert task.status == TaskStatus.COMPLETED.value
    stored = await service.get_task_status(task.task_id)
    assert stored.status == TaskStatus.COMPLETED.value


@pytest.mark.asyncio
async def test_task_status_and_listing_are_owner_scoped(fake_redis):
    service = TaskQueueService(redis_client=fake_redis, publisher=FakePublisher())
    task = await service.create_task(TaskType.DOCUMENT_PROCESS, {}, user_id=7)

    assert await service.get_task_status(task.task_id, user_id=8) is None
    assert await service.list_tasks(user_id=8) == []
    assert await service.cancel_task(task.task_id, user_id=8) is False
    assert len(await service.list_tasks(user_id=7)) == 1


@pytest.mark.asyncio
async def test_document_task_pagination_matches_older_and_legacy_results(fake_redis):
    service = TaskQueueService(redis_client=fake_redis)
    for number in range(105):
        await service._save_task(TaskInfo(
            task_id=f"new-{number:03}", task_type="document_process", status="pending",
            user_id=7, created_at="2026-12-02", payload={"document_id": 2},
        ))
    for task in (
        TaskInfo("current", "document_process", "pending", user_id=7,
                 created_at="2026-12-01", payload={"document_id": 1}),
        TaskInfo("legacy", "audio_transcribe", "completed", user_id=7,
                 created_at="2026-11-01", result={"evidence_document_id": "1"}),
        TaskInfo("private", "document_process", "pending", user_id=8,
                 created_at="2026-12-01", payload={"document_id": 1}),
    ):
        await service._save_task(task)

    options = {"task_type": None, "status": None, "limit": 1, "user_id": 7}
    first, total = await service.list_document_tasks(1, offset=0, **options)
    second, second_total = await service.list_document_tasks(1, offset=1, **options)
    assert [task.task_id for task in first + second] == ["current", "legacy"]
    assert total == second_total == 2


@pytest.mark.asyncio
async def test_global_task_endpoint_pages_beyond_latest_hundred(fake_redis, monkeypatch):
    service = TaskQueueService(redis_client=fake_redis)
    monkeypatch.setattr(task_endpoints, "task_queue_service", service)
    for number in range(103):
        await service._save_task(TaskInfo(
            task_id=f"own-{number:03}", task_type="document_process", status="pending",
            user_id=7, created_at="2026-12-02",
        ))
    await service._save_task(TaskInfo(
        task_id="other", task_type="document_process", status="pending",
        user_id=8, created_at="2026-12-02",
    ))
    page = await task_endpoints.list_tasks(
        task_type="document_process", status="pending", limit=2, document_id=None,
        offset=101, db=None, current_user=SimpleNamespace(id=7),
    )
    assert page.total == 103
    assert [task.task_id for task in page.tasks] == ["own-001", "own-000"]


@pytest.mark.asyncio
async def test_document_reprocess_blocks_active_vector_task_from_another_operator(fake_redis, monkeypatch):
    service = TaskQueueService(redis_client=fake_redis)
    monkeypatch.setattr(task_endpoints, "task_queue_service", service)
    enqueue = AsyncMock()
    monkeypatch.setattr(task_endpoints, "create_document_process_task", enqueue)
    db = SimpleNamespace(get=AsyncMock(return_value=SimpleNamespace(
        uploader_id=7, deleted_at=None, file_type="txt",
    )))
    await service._save_task(TaskInfo(
        task_id="vector", task_type="vector_embed", status="processing",
        user_id=8, payload={"document_id": 42},
    ))
    with pytest.raises(HTTPException) as denied:
        await task_endpoints.create_document_task(
            task_endpoints.CreateTaskRequest(document_id=42, reprocess=True),
            current_user=SimpleNamespace(id=7, role="user"),
            idempotency_key=None, db=db,
        )
    assert denied.value.status_code == 409
    db.get.assert_awaited_once_with(task_endpoints.Document, 42, with_for_update=True)
    enqueue.assert_not_awaited()


@pytest.mark.asyncio
async def test_document_task_list_checks_document_access_before_fetching_tasks(monkeypatch):
    document = SimpleNamespace(uploader_id=8, department="Other", is_public=False)
    result = Mock()
    result.scalar_one_or_none.return_value = document
    db = SimpleNamespace(execute=AsyncMock(return_value=result))
    caller = SimpleNamespace(id=7, role="user", department="Mine")
    listing = AsyncMock(return_value=([], 0))
    monkeypatch.setattr(task_endpoints.task_queue_service, "list_document_tasks", listing)
    options = dict(task_type=None, status=None, limit=10, document_id=1, offset=0, current_user=caller, db=db)

    with pytest.raises(AppException) as denied:
        await task_endpoints.list_tasks(**options)
    assert denied.value.code == 403
    listing.assert_not_awaited()

    document.department = caller.department
    response = await task_endpoints.list_tasks(**options)
    assert response.total == 0
    listing.assert_awaited_once_with(1, task_type=None, status=None, limit=10, offset=0, user_id=7)


@pytest.mark.asyncio
async def test_task_queue_fails_clearly_without_initialized_redis(monkeypatch):
    monkeypatch.setattr("app.services.task_queue.get_redis", lambda: None)
    service = TaskQueueService(publisher=FakePublisher())

    with pytest.raises(RuntimeError, match="Redis is not initialized"):
        await service.get_task_status("missing")


@pytest.mark.asyncio
async def test_claim_prevents_parallel_duplicate_and_terminal_replay(fake_redis):
    service = TaskQueueService(redis_client=fake_redis, publisher=FakePublisher())
    task = await service.create_task(TaskType.VECTOR_EMBED, {}, user_id=7)

    claim = await service.claim_task(task.task_id, "worker-a")
    assert claim == "claimed:worker-a"
    assert await service.claim_task(task.task_id, "worker-b") == "busy"
    await service.update_task_status(task.task_id, TaskStatus.COMPLETED, progress=100)
    await service.release_claim(task.task_id, "worker-a")
    assert await service.claim_task(task.task_id, "worker-b") == "terminal"


@pytest.mark.asyncio
async def test_consumer_success_acks_only_after_callback():
    manager = RabbitMQManager()
    message = FakeIncomingMessage({"task_id": "t1"})
    callback = AsyncMock(return_value={"ok": True})

    await manager._process_delivery("test.queue", message, callback, None)

    callback.assert_awaited_once()
    assert message.acked == 1
    assert message.nacked == []
    assert message.rejected == []


@pytest.mark.asyncio
async def test_consumer_failure_republishes_then_acks_original():
    manager = RabbitMQManager()
    manager.task_max_retries = 2
    manager._publish_retry = AsyncMock()
    failure_callback = AsyncMock()
    body = {"task_id": "t1", "request_id": "a" * 32}
    message = FakeIncomingMessage(body, {"x-retry-count": 0})

    async def fail(delivery):
        assert current_request_id() == delivery["request_id"]
        raise RuntimeError("boom")

    await manager._process_delivery("test.queue", message, fail, failure_callback)

    manager._publish_retry.assert_awaited_once()
    retry_headers = manager._publish_retry.await_args.args[2]
    assert manager._publish_retry.await_args.args[1] == body
    assert retry_headers["x-retry-count"] == 1
    assert message.acked == 1
    failure_callback.assert_awaited_once_with(
        body, 1, "RuntimeError: boom", False
    )
    assert current_request_id() is None


@pytest.mark.asyncio
async def test_consumer_exhaustion_confirms_dead_queue_before_ack():
    manager = RabbitMQManager()
    manager.task_max_retries = 2
    manager._publish_dead = AsyncMock()
    failure_callback = AsyncMock()
    message = FakeIncomingMessage({"task_id": "t1"}, {"x-retry-count": 2})

    async def fail(body):
        raise RuntimeError("poison")

    await manager._process_delivery("test.queue", message, fail, failure_callback)

    manager._publish_dead.assert_awaited_once()
    assert message.rejected == []
    assert message.acked == 1
    failure_callback.assert_awaited_once_with(
        {"task_id": "t1"}, 2, "RuntimeError: poison", True
    )


@pytest.mark.asyncio
async def test_failure_callback_error_does_not_break_confirmed_retry():
    manager = RabbitMQManager()
    manager._publish_retry = AsyncMock()
    failure_callback = AsyncMock(side_effect=RuntimeError("state store down"))
    message = FakeIncomingMessage({"task_id": "t1"})

    async def fail(body):
        raise RuntimeError("boom")

    await manager._process_delivery("test.queue", message, fail, failure_callback)

    assert message.acked == 1
    assert message.nacked == []


@pytest.mark.asyncio
async def test_retry_publish_failure_keeps_original_message():
    manager = RabbitMQManager()
    manager._publish_retry = AsyncMock(side_effect=ConnectionError("confirm lost"))
    message = FakeIncomingMessage({"task_id": "t1"})

    async def fail(body):
        raise RuntimeError("boom")

    with pytest.raises(ConnectionError):
        await manager._process_delivery("test.queue", message, fail, None)
    assert message.nacked == [True]
    assert message.acked == 0


@pytest.mark.asyncio
async def test_malformed_message_is_dead_lettered_without_callback():
    manager = RabbitMQManager()
    message = FakeIncomingMessage(b"not-json")
    callback = AsyncMock()

    await manager._process_delivery("test.queue", message, callback, None)

    callback.assert_not_awaited()
    assert message.rejected == [False]


@pytest.mark.asyncio
async def test_consumer_timeout_enters_bounded_retry():
    manager = RabbitMQManager()
    manager.task_timeout_seconds = 0.01
    manager._publish_retry = AsyncMock()
    failure_callback = AsyncMock()
    message = FakeIncomingMessage({"task_id": "slow"})

    async def slow(body):
        await asyncio.sleep(1)

    await manager._process_delivery("test.queue", message, slow, failure_callback)

    assert message.acked == 1
    failure = failure_callback.await_args.args
    assert failure[0] == {"task_id": "slow"}
    assert failure[1] == 1
    assert "TimeoutError" in failure[2]
    assert failure[3] is False


@pytest.mark.asyncio
async def test_dead_letter_task_can_be_redriven_and_claimed_again(fake_redis):
    publisher = FakePublisher()
    service = TaskQueueService(redis_client=fake_redis, publisher=publisher)
    task = await service.create_task(TaskType.DOCUMENT_PROCESS, {"document_id": 3}, user_id=7)
    body = {"task_id": task.task_id}
    await service.record_delivery_failure(body, retry_count=3, error="TimeoutError: boom", dead_lettered=True)
    assert (await service.get_task_status(task.task_id)).status == TaskStatus.DEAD_LETTER.value
    # 死信是终态，未恢复前 worker 不会再执行
    assert await service.claim_task(task.task_id, "w1") == "terminal"

    redriven = await service.republish_task(task.task_id, user_id=7)

    assert redriven.status == TaskStatus.PENDING.value
    assert redriven.metadata["redrive_count"] == 1
    assert redriven.metadata["last_dead_letter_error"] == "TimeoutError: boom"
    assert publisher.calls[-1]["headers"]["task_id"] == task.task_id
    assert (await service.claim_task(task.task_id, "w2")).startswith("claimed:")


@pytest.mark.asyncio
async def test_dead_letter_redrive_is_owner_scoped_and_rejects_live_tasks(fake_redis):
    service = TaskQueueService(redis_client=fake_redis, publisher=FakePublisher())
    task = await service.create_task(TaskType.DOCUMENT_PROCESS, {"document_id": 4}, user_id=7)

    with pytest.raises(ValueError):
        await service.republish_task(task.task_id, user_id=7)  # pending 不允许重发

    await service.record_delivery_failure({"task_id": task.task_id}, 3, "E: x", dead_lettered=True)
    with pytest.raises(LookupError):
        await service.republish_task(task.task_id, user_id=8)  # 他人任务不可见


@pytest.mark.asyncio
async def test_active_claim_defers_delivery_without_consuming_failure_budget():
    from app.core.rabbitmq import TaskClaimDeferred

    manager = RabbitMQManager()
    manager._publish_retry = AsyncMock()
    manager._publish_dead = AsyncMock()
    notify = AsyncMock()
    body = {"task_id": "still-owned", "payload": {}}
    headers = {"x-retry-count": manager.task_max_retries}
    message = FakeIncomingMessage(body, headers)
    callback = AsyncMock(side_effect=TaskClaimDeferred("lease is held"))

    await manager._process_delivery("document_process", message, callback, notify)

    manager._publish_retry.assert_awaited_once_with("document_process", body, headers)
    manager._publish_dead.assert_not_awaited()
    notify.assert_not_awaited()
    assert message.acked == 1


@pytest.mark.asyncio
async def test_only_claim_owner_can_renew_or_release(fake_redis):
    service = TaskQueueService(redis_client=fake_redis, publisher=FakePublisher())
    task = await service.create_task(TaskType.DOCUMENT_PROCESS, {"document_id": 1})
    assert await service.claim_task(task.task_id, "owner") == "claimed:owner"
    assert not await service.renew_claim(task.task_id, "stale")
    await service.release_claim(task.task_id, "stale")
    assert await service.renew_claim(task.task_id, "owner")
    assert await service.claim_task(task.task_id, "peer") == "busy"
    await service.release_claim(task.task_id, "owner")
    assert await service.claim_task(task.task_id, "peer") == "claimed:peer"
