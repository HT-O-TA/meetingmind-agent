from unittest.mock import AsyncMock
from types import SimpleNamespace

import pytest

from app.agents import shared_history
from app.agents.session_context import SessionContext
from app.core.security import AccessContext


@pytest.mark.asyncio
async def test_cross_process_history_revalidates_acl_and_content(monkeypatch):
    class Redis:
        def __init__(self):
            self.rows = {}
            self.ttl = {}

        async def lrange(self, key, start, end):
            return self.rows.get(key, [])[start:end + 1]

        def pipeline(self, *, transaction):
            assert transaction
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def lpush(self, key, item):
            self.rows.setdefault(key, []).insert(0, item)

        def ltrim(self, key, start, end):
            self.rows[key] = self.rows[key][start:end + 1]

        def expire(self, key, seconds):
            self.ttl[key] = seconds

        async def execute(self):
            return None

    redis = Redis()
    monkeypatch.setattr(shared_history, "get_redis", lambda: redis)
    scope = AccessContext(user_id=7, department="engineering")
    context = SessionContext(
        user_id=7, session_id="s", conversation_id="c", task_id="qa",
        meeting_id=2, access_scope=scope.cache_scope(),
    )
    first = shared_history.SharedConversationHistory(context, [4], object())
    await first.append("When?", {
        "answer": "Friday", "context": [{"chunk_id": 9, "content": "Launch on Friday."}],
    }, {})
    assert redis.ttl[first.key] == 3600

    search = SimpleNamespace(_fetch_chunks_from_pg=AsyncMock(return_value=[
        {"id": 9, "chunk_text": "Launch on Friday."},
    ]))
    second = shared_history.SharedConversationHistory(context, [4], search)
    items, proof = await second.read()
    assert len(items) == 1 and "Friday" in items[0] and "9" in proof
    assert search._fetch_chunks_from_pg.await_args.kwargs["access_context"].user_id == 7

    await second.append("Which day again?", {"answer": "Friday"}, proof)
    other = SessionContext(
        user_id=8, session_id="s", conversation_id="c", task_id="qa",
        meeting_id=2, access_scope=AccessContext(user_id=8).cache_scope(),
    )
    assert await shared_history.SharedConversationHistory(other, [4], search).read() == ([], {})
    search._fetch_chunks_from_pg.return_value = [{"id": 9, "chunk_text": "Launch on Monday."}]
    assert await second.read() == ([], {})
    search._fetch_chunks_from_pg.return_value = []
    assert await second.read() == ([], {})
