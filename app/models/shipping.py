from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, BigInteger, Boolean, DateTime
from app.database import Base


class ShippingMethod(Base):
    __tablename__ = "shipping_methods"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(128), nullable=False)  # e.g. "پیک موتوری (ویژه تهران)"
    cost_irr = Column(BigInteger, default=0, nullable=False)  # cost in Tomans
    description = Column(String(255), nullable=True)  # e.g. "تحویل همان روز کاری"
    is_active = Column(Boolean, default=True, nullable=False)
    sort_order = Column(Integer, default=0, nullable=False)
    created_at = Column(
        DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )

    @property
    def formatted_cost(self) -> str:
        if self.cost_irr <= 0:
            return "رایگان"
        return f"{self.cost_irr:,.0f} تومان"
