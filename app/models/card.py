from datetime import datetime
from sqlalchemy import Column, Integer, String, Boolean, DateTime
from sqlalchemy.orm import relationship
from app.database import Base

class BankCard(Base):
    __tablename__ = "bank_cards"

    id = Column(Integer, primary_key=True, index=True)
    card_number = Column(String(32), unique=True, nullable=False) # e.g. 603799...
    cardholder_name = Column(String(128), nullable=False)
    bank_name = Column(String(64), nullable=False)                # e.g. بانک ملی، بانک ملت
    iban = Column(String(64), nullable=True)                      # e.g. IR...
    
    is_active = Column(Boolean, default=True, nullable=False)
    usage_count = Column(Integer, default=0, nullable=False)      # Count of times assigned in Round-Robin
    last_used_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    orders = relationship("Order", back_populates="bank_card")

    @property
    def formatted_card_number(self) -> str:
        """Format 16-digit card number with dashes e.g. 6037-9918-1234-5678"""
        clean = "".join(filter(str.isdigit, self.card_number or ""))
        if len(clean) == 16:
            return f"{clean[0:4]}-{clean[4:8]}-{clean[8:12]}-{clean[12:16]}"
        return self.card_number

    def __repr__(self):
        return f"<BankCard(id={self.id}, bank={self.bank_name}, owner={self.cardholder_name}, usage={self.usage_count})>"
