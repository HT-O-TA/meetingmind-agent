"""Bounded cross-process history with live evidence authorization."""

import asyncio
import hashlib
import json

from app.agents.memory import MemoryWriteGate
from app.core.cache_init import get_redis
from app.core.security import AccessContext


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class SharedConversationHistory:
    MAX_TURNS = 10
    MAX_CHUNKS = 64
    TTL_SECONDS = 3600

    def __init__(self, context, document_ids, vector_service):
        self.scope = AccessContext(**(context.access_scope or {}))
        self.vector_service = vector_service
        self.meeting_id = context.meeting_id
        self.document_ids = sorted(set(document_ids or []))
        self.profile_ids = sorted(set(getattr(context, "profile_meeting_ids", ()) or ()))
        self.key = "agent:history:v1:" + _digest(json.dumps({
            "thread": context.thread_id,
            "task": context.task_id,
            "meeting": self.meeting_id,
            "documents": self.document_ids,
            "profile": self.profile_ids,
            "access": self.scope.cache_scope(),
        }, sort_keys=True))
        self.enabled = self.scope.user_id is not None and self.scope.user_id == context.user_id

    async def read(self):
        redis = get_redis()
        if redis is None or not self.enabled:
            return [], {}
        try:
            async with asyncio.timeout(2):
                rows = await redis.lrange(self.key, 0, 2)
                turns = [json.loads(row) for row in rows]
                all_chunks = {int(key) for turn in turns for key in turn["evidence"]}
                if len(all_chunks) > self.MAX_CHUNKS:
                    return [], {}
                live = {}
                if all_chunks:
                    chunks = await self.vector_service._fetch_chunks_from_pg(
                        list(all_chunks), document_ids=self.document_ids,
                        meeting_id=self.meeting_id, access_context=self.scope,
                    )
                    live = {str(chunk["id"]): _digest(chunk["chunk_text"]) for chunk in chunks}
                items, evidence = [], {}
                for turn in turns:
                    if any(live.get(key) != digest for key, digest in turn["evidence"].items()):
                        continue
                    prepared = MemoryWriteGate.conversation(turn["question"], turn["answer"])
                    if prepared:
                        items.append(f"【会话轮次】\n问: {prepared['question']}\n答: {prepared['answer']}")
                        evidence.update(turn["evidence"])
                return items, evidence
        except Exception:
            return [], {}

    async def append(self, question, state, inherited_evidence):
        redis = get_redis()
        if redis is None or not self.enabled or state.get("error") or state.get("injection_blocked"):
            return
        # Tool results and project profiles have separate authorization contracts.
        if state.get("plan") or state.get("task_contexts") or state.get("project_profile"):
            return
        prepared = MemoryWriteGate.conversation(question, state.get("answer"))
        if prepared is None:
            return
        proof = dict(inherited_evidence)
        if state.get("workflow_type") == "simple_qa":
            used_ids = {citation.get("chunk_id") for citation in state.get("citations") or []}
            if not used_ids:
                return
        else:
            used_ids = None
        for chunk in state.get("context") or []:
            if not isinstance(chunk, dict):
                return
            chunk_id = chunk.get("chunk_id")
            if used_ids is not None and chunk_id not in used_ids:
                continue
            content = chunk.get("content") or chunk.get("chunk_text")
            if not isinstance(chunk_id, int) or not isinstance(content, str):
                return
            proof[str(chunk_id)] = _digest(content)
        if len(proof) > self.MAX_CHUNKS:
            return
        try:
            async with asyncio.timeout(0.25):
                async with redis.pipeline(transaction=True) as pipe:
                    pipe.lpush(self.key, json.dumps({**prepared, "evidence": proof}, ensure_ascii=False))
                    pipe.ltrim(self.key, 0, self.MAX_TURNS - 1)
                    pipe.expire(self.key, self.TTL_SECONDS)
                    await pipe.execute()
        except Exception:
            return
