"""Read the public projection of persisted tool execution audits."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.human_in_the_loop import get_hitl_service
from app.core.deps import get_current_user
from app.core.response import Response
from app.core.security import is_admin_user
from app.db.database import get_db
from app.models.tool_execution import ToolExecutionAudit
from app.models.user import User

router = APIRouter()


@router.get("", response_model=Response)
async def list_tool_audits(
    agent_run_id: str | None = Query(default=None, min_length=1, max_length=64),
    limit: int = Query(default=50, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    confirmation_request_id: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    audit = ToolExecutionAudit
    query = select(
        audit.id, audit.agent_run_id, audit.tool_name, audit.status, audit.risk_level,
        audit.operation_type, audit.confirmation_status, audit.error_category,
        audit.created_at, audit.completed_at,
    )
    if agent_run_id:
        query = query.where(audit.agent_run_id == agent_run_id)
    if not agent_run_id or confirmation_request_id or not is_admin_user(current_user):
        query = query.where(audit.user_id == current_user.id)
    if confirmation_request_id:
        if not agent_run_id:
            return Response.ok([])
        confirmation = await get_hitl_service().get_request_status(
            confirmation_request_id, current_user.id,
        )
        details = (confirmation or {}).get("details") or {}
        idempotency_key = details.get("idempotency_key")
        if (
            (confirmation or {}).get("status") != "approved"
            or details.get("agent_run_id") != agent_run_id
            or not idempotency_key
        ):
            return Response.ok([])
        query = query.where(
            audit.idempotency_key == idempotency_key,
            audit.confirmation_status == "approved",
        )
    rows = await db.execute(query.order_by(audit.created_at.desc(), audit.id.desc()).offset(offset).limit(limit))
    return Response.ok([dict(row) for row in rows.mappings()])
