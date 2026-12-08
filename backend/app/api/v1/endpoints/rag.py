"""RAG 问答 API"""
import asyncio
import json
import uuid

import anyio
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.database import AsyncSessionLocal, get_db
from app.schemas.rag import RAGAskRequest
from app.services.rag_service import RAGService
from app.services.vector_search_service import VectorSearchService
from app.services.llm_service import LLMService
from app.core.response import Response
from app.core.config import settings
from app.core.deps import get_current_user
from app.core.logger import app_logger
from app.core.security import AccessContext
from app.models.user import User
from app.schemas.rag import RAGAPIResponse
from app.core.rate_limiter import user_rate_limit

router = APIRouter(tags=["RAG 问答"])
rag_rate_limit = user_rate_limit(
    "rag", settings.RATE_LIMIT_RAG_COUNT, settings.RATE_LIMIT_RAG_WINDOW_SECONDS,
)


async def _build_rag_service(db: AsyncSession) -> RAGService:
    """获取 RAG 服务实例"""
    vector_service = VectorSearchService(db)
    await vector_service.check_pgvector_support()
    await vector_service.check_milvus_support()
    llm_service = LLMService()
    return RAGService(vector_service=vector_service, llm_service=llm_service)


async def get_rag_service(db: AsyncSession = Depends(get_db)) -> RAGService:
    return await _build_rag_service(db)


@router.post("/ask", summary="RAG 智能问答", response_model=RAGAPIResponse)
async def rag_ask(
    request: RAGAskRequest,
    current_user: User = Depends(get_current_user),
    _rate_limit: None = Depends(rag_rate_limit),
    rag_service: RAGService = Depends(get_rag_service),
):
    """
    RAG 智能问答接口

    - **question**: 用户问题（必填）
    - **top_k**: 检索返回数量（默认 5）
    - **meeting_id**: 指定会议ID（可选）
    - **department**: 指定部门（可选）
    - **similarity_threshold**: 相似度阈值（默认 0.0）
    - **use_llm**: 是否使用 LLM 生成回答（默认 True）
    """
    return Response.ok(await _ask(request, AccessContext.from_user(current_user), rag_service))


async def _ask(request, access_context, rag_service, **kwargs):
    result = await rag_service.ask(
        question=request.question,
        top_k=request.top_k if request.top_k is not None else settings.TOP_K_DEFAULT,
        meeting_id=request.meeting_id,
        department=request.department,
        similarity_threshold=(
            request.similarity_threshold
            if request.similarity_threshold is not None
            else settings.SIMILARITY_THRESHOLD
        ),
        use_llm=request.use_llm,
        access_context=access_context,
        **kwargs,
    )
    return {**result, "answer_id": str(uuid.uuid4())}


@router.post("/ask-stream", summary="RAG 流式问答", response_class=StreamingResponse)
async def rag_ask_stream(
    request: RAGAskRequest,
    current_user: User = Depends(get_current_user),
    _rate_limit: None = Depends(rag_rate_limit),
):
    access_context = AccessContext.from_user(current_user)

    async def events():
        queue = asyncio.Queue()

        async def report(phase):
            await queue.put(("progress", {"phase": phase}))

        async def run():
            try:
                # FastAPI may close request dependencies before sending a streaming body.
                async with AsyncSessionLocal() as db:
                    rag_service = await _build_rag_service(db)
                    try:
                        result = await _ask(request, access_context, rag_service, on_progress=report)
                    finally:
                        await rag_service.llm_service.aclose()
                await queue.put(("result", result))
            except Exception as error:
                app_logger.warning("RAG stream failed: {}", type(error).__name__)
                await queue.put(("error", {"message": "检索暂时不可用，请稍后重试"}))

        await report("retrieving")
        task = asyncio.create_task(run())
        try:
            while True:
                try:
                    event, data = await asyncio.wait_for(queue.get(), timeout=1)
                except TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                yield f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                if event != "progress":
                    break
        finally:
            task.cancel()
            with anyio.move_on_after(2, shield=True):
                await asyncio.wait({task})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
