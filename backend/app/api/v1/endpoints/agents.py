"""Agent 查询、流式事件与高风险工具确认端点。"""
import asyncio
import time
from anyio import move_on_after
from typing import Annotated, Optional, List, Dict, Any
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from app.services.llm_service import LLMService
from app.services.vector_search_service import VectorSearchService
from app.agents.agent_service import AgentService
from app.agents.session_context import SessionContext, generate_session_id, generate_conversation_id
from app.core.dependencies import get_llm_service, get_vector_search_service
from app.core.logger import app_logger
from app.core.deps import get_current_user
from app.core.security import AccessContext, user_role_value
from app.core.config import settings
from app.core.rate_limiter import user_rate_limit
from app.models.user import User
from app.agents.memory import SessionMemoryStore
import json


class ConfirmationResponse(BaseModel):
    """确认响应请求"""
    request_id: str
    response: str


class ConfirmationResumeRequest(BaseModel):
    """确认并恢复执行请求"""
    request_id: str
    response: str = "approved"


router = APIRouter(tags=["Agent"])

# AgentService/ToolManager/VectorSearchService 都持有请求级依赖，禁止跨请求复用。
# 进程内容器保留给任务空间管理，会话上下文通过 Redis 在进程间共享。
_memory_store = SessionMemoryStore(max_sessions=1000, max_raw_turns=10)


async def get_agent_service(
    llm_service: LLMService,
    vector_search_service: VectorSearchService,
    enable_human_in_the_loop: bool = False,
) -> AgentService:
    """构造请求级 AgentService。"""
    return AgentService(
        llm_service=llm_service,
        vector_search_service=vector_search_service,
        enable_human_in_the_loop=enable_human_in_the_loop,
        max_short_term_turns=10,
        memory_store=_memory_store,
        shared_session_history=True,
    )


class AgentQueryRequest(BaseModel):
    """Agent 查询请求

    ID 体系说明：
    - session_id: 浏览器会话（前端生成，隔离标签页）
    - conversation_id: 对话ID（可选，用于恢复对话）
    - thread_id 由后端自动生成: f"{user_id}:{session_id}:{conversation_id}"
    - meeting_id: 业务域过滤（可选）
    """
    question: str = Field(min_length=1, max_length=20000)
    meeting_id: Optional[int] = None
    profile_meeting_ids: list[Annotated[int, Field(gt=0)]] = Field(default_factory=list, max_length=5)
    document_ids: Optional[List[int]] = None
    session_id: Optional[str] = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    conversation_id: Optional[str] = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    task_id: Optional[str] = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")
    enable_human_in_the_loop: bool = False
    # 本轮是否明确授权可撤销的内部写操作（MEDIUM 风险）。只由前端显式勾选传入，
    # 后端不再从问题文本推断授权。
    explicit_write_authorization: bool = False


def _write_authorization(request: "AgentQueryRequest", user: User) -> bool:
    """请求级写授权：只读用户的勾选一律无效（批量入口不接受该字段，保持 fail-closed）。"""
    return request.explicit_write_authorization is True and user_role_value(user) != "readonly"


class AgentBatchRequest(BaseModel):
    """Agent 批量查询请求"""
    questions: List[Annotated[str, Field(min_length=1, max_length=20000)]] = Field(
        min_length=1, max_length=20
    )
    meeting_id: Optional[int] = None
    document_ids: Optional[List[int]] = None
    session_id: Optional[str] = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    conversation_id: Optional[str] = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    task_id: Optional[str] = Field(default=None, min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")


@router.post("/query")
async def agent_query(
    request: AgentQueryRequest,
    current_user: User = Depends(get_current_user),
    _rate_limit: None = Depends(user_rate_limit(
        "agent",
        settings.RATE_LIMIT_AGENT_COUNT,
        settings.RATE_LIMIT_AGENT_WINDOW_SECONDS,
    )),
    llm_service: LLMService = Depends(get_llm_service),
    vector_search_service: VectorSearchService = Depends(get_vector_search_service),
):
    start_time = time.time()
    
    agent_service = await get_agent_service(
        llm_service=llm_service,
        vector_search_service=vector_search_service,
        enable_human_in_the_loop=request.enable_human_in_the_loop
    )

    # 构建 SessionContext（统一四层 ID）
    context = SessionContext(
        user_id=current_user.id,
        session_id=request.session_id or generate_session_id(),
        conversation_id=request.conversation_id or generate_conversation_id(),
        meeting_id=request.meeting_id,
        task_id=request.task_id,
        access_scope=AccessContext.from_user(current_user).cache_scope(),
        profile_meeting_ids=tuple(request.profile_meeting_ids),
    )

    app_logger.info(f"[API] Agent查询 - thread_id: {context.thread_id}")

    result = await agent_service.process_query_with_context(
        question=request.question,
        context=context,
        document_ids=request.document_ids,
        explicit_write_authorization=_write_authorization(request, current_user),
    )

    latency_ms = (time.time() - start_time) * 1000
    response_data = {
        "success": result.success,
        "task_type": result.task_type.value if result.task_type else "qa",
        "workflow_type": result.workflow_type.value if result.workflow_type else None,
        "route_reason": result.route_reason,
        "retrieval_confidence": result.retrieval_confidence,
        "plan_confidence": result.plan_confidence,
        "uncertainty_flags": result.uncertainty_flags,
        "citations": result.citations,
        "validation_errors": result.validation_errors,
        "policy_results": result.policy_results,
        "risk_level": result.risk_level.value if result.risk_level else None,
        "requires_confirmation": result.requires_confirmation,
        "confirmation_status": result.confirmation_status,
        "pending_action": result.pending_action,
        "answer": result.answer,
        "minutes": result.minutes,
        "todos": result.todos,
        "controversies": result.controversies,
        "error": result.error,
        "failure": result.failure,
        "plan": result.plan,
        "latency_ms": round(latency_ms, 2),
        # 返回会话上下文信息，供前端保存
        "session_id": context.session_id,
        "conversation_id": context.conversation_id,
        "thread_id": context.thread_id,
        "task_id": context.task_id,
        "meeting_id": context.meeting_id,
        # 结构化路由决策结果
        "route_decision": result.route_decision.to_dict() if result.route_decision and hasattr(result.route_decision, "to_dict") else None,
        "route_confidence": result.route_decision.confidence if result.route_decision else None,
        "route_candidates": result.route_decision.candidates if result.route_decision else None,
        "route_decision_trace": result.route_decision.decision_trace if result.route_decision else None,
        "structured_outputs": result.structured_outputs,
        "budget_ledger": result.budget_ledger,
        "context_manifest": result.context_manifest,
    }

    # 合并 metadata 中的额外信息
    if hasattr(result, 'metadata') and result.metadata:
        response_data["metadata"] = result.metadata

    return response_data


@router.post("/query-stream")
async def agent_query_stream(
    request: AgentQueryRequest,
    current_user: User = Depends(get_current_user),
    _rate_limit: None = Depends(user_rate_limit(
        "agent_stream",
        settings.RATE_LIMIT_AGENT_STREAM_COUNT,
        settings.RATE_LIMIT_AGENT_STREAM_WINDOW_SECONDS,
    )),
    llm_service: LLMService = Depends(get_llm_service),
    vector_search_service: VectorSearchService = Depends(get_vector_search_service),
):
    """Agent 流式查询；仅返回可公开进度、确认请求和最终结果。"""
    
    async def generate():
        queue: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
        task: Optional[asyncio.Task] = None

        async def event_callback(event_type, data):
            if event_type == "thought":
                event_type = "progress"
                data = {
                    "phase": data.get("phase"),
                    "agent_id": data.get("agent_id"),
                    "action": data.get("action"),
                    "step": data.get("step"),
                    "detail": data.get("thought"),
                    "observation": data.get("observation"),
                }
            await queue.put({"type": event_type, "data": data})

        agent_service = await get_agent_service(
            llm_service=llm_service,
            vector_search_service=vector_search_service,
            enable_human_in_the_loop=request.enable_human_in_the_loop
        )

        # 构建 SessionContext（统一四层 ID）
        context = SessionContext(
            user_id=current_user.id,
            session_id=request.session_id or generate_session_id(),
            conversation_id=request.conversation_id or generate_conversation_id(),
            meeting_id=request.meeting_id,
            task_id=request.task_id,
            access_scope=AccessContext.from_user(current_user).cache_scope(),
            profile_meeting_ids=tuple(request.profile_meeting_ids),
        )

        app_logger.info(f"[API] Agent流式查询 - thread_id: {context.thread_id}")

        try:
            task = asyncio.create_task(agent_service.process_query_with_context(
                question=request.question,
                context=context,
                document_ids=request.document_ids,
                event_callback=event_callback,
                explicit_write_authorization=_write_authorization(request, current_user),
            ))

            while not task.done() or not queue.empty():
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=0.1)
                except asyncio.TimeoutError:
                    continue

                message = json.dumps(event, ensure_ascii=False)
                yield f"data: {message}\n\n"

            result = await task
            if result.failure:
                payload = json.dumps({"type": "error", "data": result.failure}, ensure_ascii=False)
                yield f"data: {payload}\n\n"

            # 返回最终结果
            final_result = {
                "success": result.success,
                "task_type": result.task_type.value if result.task_type else "qa",
                "workflow_type": result.workflow_type.value if result.workflow_type else None,
                "route_reason": result.route_reason,
                "retrieval_confidence": result.retrieval_confidence,
                "plan_confidence": result.plan_confidence,
                "uncertainty_flags": result.uncertainty_flags,
                "citations": result.citations,
                "validation_errors": result.validation_errors,
                "policy_results": result.policy_results,
                "risk_level": result.risk_level.value if result.risk_level else None,
                "requires_confirmation": result.requires_confirmation,
                "confirmation_status": result.confirmation_status,
                "pending_action": result.pending_action,
                "answer": result.answer,
                "minutes": result.minutes,
                "todos": result.todos,
                "controversies": result.controversies,
                "error": result.error,
                "failure": result.failure,
                "plan": result.plan,
                "budget_ledger": result.budget_ledger,
                "context_manifest": result.context_manifest,
                # 返回会话上下文信息，供前端保存
                "session_id": context.session_id,
                "conversation_id": context.conversation_id,
                "thread_id": context.thread_id,
                "task_id": context.task_id,
                "meeting_id": context.meeting_id,
            }
            message = json.dumps({"type": "final", "data": final_result}, ensure_ascii=False)
            yield f"data: {message}\n\n"
            yield "data: [DONE]\n\n"
        except Exception as e:
            app_logger.exception(f"[API] Agent流式查询失败: {e}")
            error = json.dumps(
                {"type": "error", "data": {"message": "Agent stream failed"}},
                ensure_ascii=False,
            )
            yield f"data: {error}\n\n"
            yield "data: [DONE]\n\n"
        finally:
            if task and not task.done():
                task.cancel()
                with move_on_after(2, shield=True):
                    await asyncio.gather(task, return_exceptions=True)
    
    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/batch")
async def agent_batch_query(
    request: AgentBatchRequest,
    current_user: User = Depends(get_current_user),
    _rate_limit: None = Depends(user_rate_limit(
        "agent_batch",
        settings.RATE_LIMIT_AGENT_BATCH_COUNT,
        settings.RATE_LIMIT_AGENT_BATCH_WINDOW_SECONDS,
    )),
    llm_service: LLMService = Depends(get_llm_service),
    vector_search_service: VectorSearchService = Depends(get_vector_search_service),
):
    agent_service = await get_agent_service(
        llm_service=llm_service,
        vector_search_service=vector_search_service,
    )

    context = SessionContext(
        user_id=current_user.id,
        session_id=request.session_id or generate_session_id(),
        conversation_id=request.conversation_id or generate_conversation_id(),
        meeting_id=request.meeting_id,
        task_id=request.task_id,
        access_scope=AccessContext.from_user(current_user).cache_scope(),
    )
    results = await agent_service.process_batch(
        questions=request.questions,
        meeting_id=request.meeting_id,
        document_ids=request.document_ids,
        context=context,
    )

    return {
        "task_id": context.task_id,
        "results": [
            {
                "success": r.success,
                "task_type": r.task_type.value if r.task_type else "qa",
                "workflow_type": r.workflow_type.value if r.workflow_type else None,
                "risk_level": r.risk_level.value if r.risk_level else None,
                "confirmation_status": r.confirmation_status,
                "policy_results": r.policy_results,
                "answer": r.answer,
                "citations": r.citations,
                "error": r.error,
                "budget_ledger": r.budget_ledger,
                "context_manifest": r.context_manifest,
            }
            for r in results
        ]
    }


# ==================== 人机协作 API 端点 ====================

@router.get("/confirmations/pending")
async def get_pending_confirmations(
    llm_service: LLMService = Depends(get_llm_service),
    vector_search_service: VectorSearchService = Depends(get_vector_search_service),
    current_user: User = Depends(get_current_user),
):
    """获取所有待处理的确认请求"""
    agent_service = await get_agent_service(
        llm_service=llm_service,
        vector_search_service=vector_search_service,
    )
    return {"pending_requests": await agent_service.get_pending_confirmations(current_user.id)}


@router.get("/confirmations/history")
async def get_confirmation_history(
    limit: int = 50,
    llm_service: LLMService = Depends(get_llm_service),
    vector_search_service: VectorSearchService = Depends(get_vector_search_service),
    current_user: User = Depends(get_current_user),
):
    """获取确认请求历史"""
    agent_service = await get_agent_service(
        llm_service=llm_service,
        vector_search_service=vector_search_service,
    )
    return {"history": await agent_service.get_confirmation_history(limit, current_user.id)}


@router.get("/confirmations/{request_id}")
async def get_confirmation_by_id(
    request_id: str,
    llm_service: LLMService = Depends(get_llm_service),
    vector_search_service: VectorSearchService = Depends(get_vector_search_service),
    current_user: User = Depends(get_current_user),
):
    """根据ID获取确认请求详情"""
    agent_service = await get_agent_service(
        llm_service=llm_service,
        vector_search_service=vector_search_service,
    )
    result = await agent_service.get_confirmation_by_id(request_id, current_user.id)
    if result:
        return result
    return {"error": f"确认请求 {request_id} 不存在"}


@router.post("/confirmations/respond")
async def respond_to_confirmation(
    request: ConfirmationResponse,
    llm_service: LLMService = Depends(get_llm_service),
    vector_search_service: VectorSearchService = Depends(get_vector_search_service),
    current_user: User = Depends(get_current_user),
):
    """响应用户确认请求"""
    agent_service = await get_agent_service(
        llm_service=llm_service,
        vector_search_service=vector_search_service,
    )
    
    success = await agent_service.respond_to_confirmation(
        request.request_id, request.response, current_user.id
    )
    
    if success:
        return {"message": f"已响应确认请求 {request.request_id}", "response": request.response}
    return {"error": f"响应失败，请求 {request.request_id} 不存在或已处理"}


@router.post("/confirmations/resume")
async def resume_confirmation(
    request: ConfirmationResumeRequest,
    llm_service: LLMService = Depends(get_llm_service),
    vector_search_service: VectorSearchService = Depends(get_vector_search_service),
    current_user: User = Depends(get_current_user),
):
    """确认后恢复 Agent 执行"""
    agent_service = await get_agent_service(
        llm_service=llm_service,
        vector_search_service=vector_search_service,
        enable_human_in_the_loop=True,
    )
    # Keep the public AgentService resume signature compatible with older
    # adapters while supplying the current authorization scope internally.
    agent_service.resume_access_scope = AccessContext.from_user(current_user).cache_scope()
    return await agent_service.resume_confirmation(
        request.request_id, request.response, current_user.id
    )
