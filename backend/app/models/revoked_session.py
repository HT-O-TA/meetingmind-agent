from sqlalchemy import Column, DateTime, String

from app.db.database import Base


class RevokedSession(Base):
    __tablename__ = "revoked_sessions"

    fingerprint = Column(String(64), primary_key=True)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)
