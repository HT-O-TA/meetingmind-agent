from sqlalchemy import JSON, Column, DateTime, Integer, func

from app.db.database import Base


class UserAdminAudit(Base):
    __tablename__ = "user_admin_audits"

    id = Column(Integer, primary_key=True)
    actor_user_id = Column(Integer, nullable=False, index=True)
    target_user_id = Column(Integer, nullable=False, index=True)
    changes = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
