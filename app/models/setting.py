from datetime import datetime
from sqlalchemy import Column, String, Text, DateTime
from app.database import Base

class AppSetting(Base):
    __tablename__ = "settings"

    key = Column(String(64), primary_key=True, index=True)
    value = Column(Text, nullable=False)
    description = Column(String(255), nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def __repr__(self):
        return f"<AppSetting(key={self.key}, value={self.value})>"
