from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey, Boolean
from sqlalchemy.orm import relationship
from app.database import Base


class BroadcastLog(Base):
    __tablename__ = "broadcast_logs"

    id = Column(Integer, primary_key=True, index=True)
    target_type = Column(
        String(32), nullable=False
    )  # ALL, RETAIL, WHOLESALE, HAS_ORDERS, HAS_WALLET, DIRECT_USER
    target_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    message_text = Column(Text, nullable=False)
    has_photo = Column(Boolean, default=False)
    photo_url = Column(String(255), nullable=True)

    button_text = Column(String(128), nullable=True)
    button_url = Column(String(255), nullable=True)

    total_recipients = Column(Integer, default=0)
    sent_count = Column(Integer, default=0)
    failed_count = Column(Integer, default=0)

    sender_admin = Column(String(64), nullable=True)
    created_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        index=True,
    )

    # Relationship
    target_user = relationship("User", foreign_keys=[target_user_id])
