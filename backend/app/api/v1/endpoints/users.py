from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi import Response as FastAPIResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import delete, func
from sqlalchemy.dialects.postgresql import insert

from app.core.deps import get_admin_user, get_current_user
from app.core.response import PageResponse, Response
from app.core.exceptions import AppException
from app.core.security import create_access_token, decode_access_token, is_admin_user, session_fingerprint
from app.db.database import get_db
from app.models.user import User
from app.models.revoked_session import RevokedSession
from app.schemas.user import AdminUserOut, AdminUserUpdate, TokenOut, UserCreate, UserLogin, UserOut
from app.services.user_service import UserService
from app.core.config import settings
from app.core.rate_limiter import enforce_anonymous_rate_limit
from app.api.v1.router_policy import enabled_router_specs


router = APIRouter()


def _user_with_capabilities(user: User) -> UserOut:
    trace_available = is_admin_user(user) and any(
        name == "trace" for name, _, _ in enabled_router_specs(settings.APP_ENV)
    )
    return UserOut.model_validate(user).model_copy(update={"trace_available": trace_available})


@router.get("/admin", response_model=PageResponse)
async def list_managed_accounts(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    keyword: str | None = Query(None, max_length=128),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    users, total = await UserService(db).admin_list(page=page, page_size=page_size, keyword=keyword)
    return PageResponse(
        data=[AdminUserOut.model_validate(user) for user in users], total=total,
        page=page, page_size=page_size, total_pages=(total + page_size - 1) // page_size,
    )


@router.patch("/admin/{user_id}", response_model=Response)
async def update_managed_account(
    user_id: int,
    data: AdminUserUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_admin_user),
):
    user = await UserService(db).admin_update(user_id, data, current_user.id)
    return Response.ok(AdminUserOut.model_validate(user))


@router.post("/register", response_model=Response)
async def register(
    data: UserCreate,
    request: Request,
    response: FastAPIResponse,
    db: AsyncSession = Depends(get_db),
):
    await enforce_anonymous_rate_limit(
        request=request,
        response=response,
        bucket="register",
        limit=settings.RATE_LIMIT_REGISTER_COUNT,
        window=settings.RATE_LIMIT_REGISTER_WINDOW_SECONDS,
    )
    user = await UserService(db).create(data)
    return Response.created(UserOut.model_validate(user), "注册成功")


@router.post("/login", response_model=Response)
async def login(
    data: UserLogin,
    request: Request,
    response: FastAPIResponse,
    db: AsyncSession = Depends(get_db),
):
    await enforce_anonymous_rate_limit(
        request=request,
        response=response,
        bucket="login",
        limit=settings.RATE_LIMIT_LOGIN_COUNT,
        window=settings.RATE_LIMIT_LOGIN_WINDOW_SECONDS,
        subject=data.username,
    )
    user = await UserService(db).authenticate(data.username, data.password)
    token = create_access_token({"sub": str(user.id), "username": user.username})
    return Response.ok(TokenOut(access_token=token, user=_user_with_capabilities(user)), "登录成功")


@router.get("/me", response_model=Response)
async def get_me(current_user: User = Depends(get_current_user)):
    return Response.ok(_user_with_capabilities(current_user))


@router.post("/logout", response_model=Response)
async def logout(
    authorization: str = Header(),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    credential = authorization.split(" ", 1)[1]
    claims = decode_access_token(credential)
    if not claims:
        raise AppException("令牌无效或已过期", 401)
    expires_at = datetime.fromtimestamp(claims["exp"], timezone.utc)
    statement = insert(RevokedSession).values(
        fingerprint=session_fingerprint(credential), expires_at=expires_at,
    ).on_conflict_do_nothing(index_elements=[RevokedSession.fingerprint])
    await db.execute(statement)
    await db.execute(delete(RevokedSession).where(
        RevokedSession.expires_at < func.date_trunc("second", func.now()),
    ))
    await db.commit()
    return Response.ok()
