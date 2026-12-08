from typing import Optional

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.security import get_password_hash, is_admin_user, verify_password
from app.models.user import User, UserRole
from app.models.user_admin_audit import UserAdminAudit
from app.schemas.user import AdminUserUpdate, UserCreate


class UserService:
    """维护账号身份及管理员修改。"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_username(self, username: str) -> Optional[User]:
        result = await self.db.execute(select(User).where(User.username == username))
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> Optional[User]:
        result = await self.db.execute(select(User).where(User.email == email))
        return result.scalar_one_or_none()

    async def create(self, data: UserCreate) -> User:
        if await self.get_by_username(data.username):
            raise AppException("用户名已存在", 400)
        if await self.get_by_email(data.email):
            raise AppException("邮箱已被注册", 400)

        user = User(
            username=data.username,
            email=data.email,
            hashed_password=get_password_hash(data.password),
            full_name=data.full_name,
            department=data.department,
            role=UserRole.user.value,
        )
        self.db.add(user)
        await self.db.commit()
        await self.db.refresh(user)
        return user

    async def authenticate(self, username: str, password: str) -> User:
        user = await self.get_by_username(username)
        if not user or not verify_password(password, user.hashed_password):
            raise AppException("用户名或密码错误", 401)
        if not user.is_active:
            raise AppException("账号已被禁用", 403)
        return user

    async def admin_list(self, *, page: int, page_size: int, keyword: str | None):
        query = select(User)
        if keyword and keyword.strip():
            term = keyword.strip()
            query = query.where(or_(
                User.username.icontains(term, autoescape=True),
                User.email.icontains(term, autoescape=True),
                User.full_name.icontains(term, autoescape=True),
            ))
        total = await self.db.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self.db.scalars(query.order_by(User.id.desc()).offset((page - 1) * page_size).limit(page_size))
        return rows.all(), total or 0

    async def admin_update(self, user_id: int, data: AdminUserUpdate, actor_id: int) -> User:
        # All management writers serialize through the same PostgreSQL transaction lock.
        await self.db.execute(select(func.pg_advisory_xact_lock(1_752_514_337)))
        actor = await self.db.scalar(select(User).where(User.id == actor_id).execution_options(populate_existing=True))
        if not actor or not actor.is_active or not is_admin_user(actor):
            raise AppException("仅启用的管理员可修改账号", 403)

        target = actor if user_id == actor_id else await self.db.scalar(
            select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True)
        )
        if target is None:
            raise AppException("账号不存在", 404)

        updates = data.model_dump(mode="json", exclude_unset=True)
        if "department" in updates:
            updates["department"] = updates["department"] or None
        if user_id == actor_id and updates.get("is_active") is False:
            raise AppException("不能禁用当前登录账号", 409)
        would_remove_admin = target.is_active and is_admin_user(target) and (
            updates.get("is_active") is False or updates.get("role", target.role) != UserRole.admin.value
        )
        if would_remove_admin:
            remaining = await self.db.scalar(select(User.id).where(
                User.id != user_id, User.role == UserRole.admin.value, User.is_active.is_(True),
            ).limit(1))
            if remaining is None:
                raise AppException("必须保留至少一个启用的管理员", 409)

        changes = {}
        for field, value in updates.items():
            previous = getattr(target, field)
            if previous != value:
                changes[field] = {"before": previous, "after": value}
                setattr(target, field, value)
        if changes:
            self.db.add(UserAdminAudit(actor_user_id=actor_id, target_user_id=user_id, changes=changes))
            await self.db.commit()
        return target
