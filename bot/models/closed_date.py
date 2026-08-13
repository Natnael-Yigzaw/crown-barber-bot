from sqlalchemy import Boolean, Column, Date, DateTime, Integer, String, func

from bot.services.database import Base


class ClosedDate(Base):
    __tablename__ = 'closed_dates'

    id = Column(Integer, primary_key=True, autoincrement=True)
    closed_date = Column(Date, nullable=False, unique=True, index=True)
    reason = Column(String(255), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
