import enum
from datetime import datetime, timezone
from sqlalchemy import Column, Integer, BigInteger, String, Float, Boolean, DateTime
from app.database import Base

class DiscountType(str, enum.Enum):
    PERCENTAGE = "PERCENTAGE"       # درصد تخفیف (مثلاً ۲۰٪)
    FIXED_TOMAN = "FIXED_TOMAN"     # مبلغ ثابت تخفیف به تومان (مثلاً ۵۰,۰۰۰ تومان)

class Coupon(Base):
    __tablename__ = "coupons"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(64), unique=True, index=True, nullable=False)
    discount_type = Column(String(32), default=DiscountType.PERCENTAGE.value, nullable=False)
    discount_value = Column(Float, nullable=False) # e.g. 15.0 for 15% or 50000 for 50,000 Tomans
    max_discount_amount_irr = Column(BigInteger, nullable=True) # Maximum discount limit for percentage
    min_order_amount_irr = Column(BigInteger, nullable=True)    # Minimum items total required
    max_uses = Column(Integer, nullable=True)                   # Global maximum uses
    used_count = Column(Integer, default=0, nullable=False)
    expires_at = Column(DateTime, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

    def is_valid(self, order_amount_irr: int = 0) -> tuple[bool, str]:
        """Validate coupon availability, expiration, usage limit, and minimum order amount"""
        if not self.is_active:
            return False, "This coupon code is inactive."

        if self.expires_at and datetime.now(timezone.utc).replace(tzinfo=None) > self.expires_at:
            return False, "This coupon code has expired."

        if self.max_uses is not None and self.used_count >= self.max_uses:
            return False, "This coupon code has reached its maximum usage limit."

        if self.min_order_amount_irr and order_amount_irr < self.min_order_amount_irr:
            min_usd = float(self.min_order_amount_irr) / 100.0
            return False, f"Minimum order amount to apply this coupon is ${min_usd:,.2f}."

        return True, ""

    def calculate_discount(self, order_amount_irr: int) -> int:
        """Calculate discount amount in Tomans"""
        valid, _ = self.is_valid(order_amount_irr)
        if not valid or order_amount_irr <= 0:
            return 0

        if self.discount_type == DiscountType.PERCENTAGE.value:
            discount = int(order_amount_irr * (self.discount_value / 100.0))
            if self.max_discount_amount_irr and self.max_discount_amount_irr > 0:
                discount = min(discount, int(self.max_discount_amount_irr))
            return min(discount, order_amount_irr)
        else: # FIXED_TOMAN
            discount = int(self.discount_value)
            return min(discount, order_amount_irr)

    def __repr__(self):
        return f"<Coupon(code={self.code}, type={self.discount_type}, value={self.discount_value})>"
