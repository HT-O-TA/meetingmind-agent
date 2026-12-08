"""
用户认证依赖注入模块

提供用户认证相关的依赖注入函数：
- get_current_user: 获取当前登录用户（必需）
- get_optional_user: 获取当前用户（可选，未登录返回 None）

通过 Authorization 请求头中的 Bearer Token 进行认证
"""
from fastapi import Depends, Header
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional
from app.db.database import get_db
from app.core.security import decode_access_token, is_admin_user, session_fingerprint
from app.core.exceptions import AppException
from app.models.user import User
from app.models.revoked_session import RevokedSession


async def get_current_user(
    authorization: Optional[str] = Header(None),
    db: AsyncSession = Depends(get_db),
) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise AppException("未提供认证令牌", 401)
    token = authorization.split(" ", 1)[1]
    payload = decode_access_token(token)
    if not payload:
        raise AppException("令牌无效或已过期", 401)
    try:
        user_id = int(payload.get("sub", 0))
    except (TypeError, ValueError) as exc:
        raise AppException("令牌无效或已过期", 401) from exc
    if user_id <= 0:
        raise AppException("令牌无效或已过期", 401)
    revoked = select(RevokedSession.fingerprint).where(
        RevokedSession.fingerprint == session_fingerprint(token),
    ).exists()
    result = await db.execute(select(User).where(User.id == user_id, ~revoked))
    user = result.scalar_one_or_none()
    if not user or not user.is_active:
        raise AppException("用户不存在或已禁用", 401)
    return user


async def get_optional_user(
    authorization: Optional[str] = Header(None),
    db: AsyncSession = Depends(get_db),
) -> Optional[User]:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    try:
        return await get_current_user(authorization, db)
    except AppException:
        return None


async def get_admin_user(current_user: User = Depends(get_current_user)) -> User:
    """仅管理员可访问的依赖。"""
    if not is_admin_user(current_user):
        raise AppException("仅管理员可执行此操作", 403)
    return current_user
