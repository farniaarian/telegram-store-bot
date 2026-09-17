import enum
from datetime import datetime, timezone
from sqlalchemy import (
    Column,
    Integer,
    BigInteger,
    String,
    Boolean,
    DateTime,
    ForeignKey,
)
from sqlalchemy.orm import relationship
from app.database import Base


class CustomerType(str, enum.Enum):
    RETAIL = "RETAIL"  # مشتری عادی
    WHOLESALE = "WHOLESALE"  # همکار / عمده‌فروش
    VISITOR = "VISITOR"  # ویزیتور / بازاریاب


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    telegram_id = Column(BigInteger, unique=True, index=True, nullable=True)
    username = Column(String(128), nullable=True)
    full_name = Column(String(255), nullable=True)
    phone_number = Column(String(64), nullable=True)
    address = Column(String(500), nullable=True)
    postal_code = Column(String(32), nullable=True)
    preferred_currency = Column(
        String(8), default="IRT", nullable=False
    )  # "IRT", "USD", "EUR"
    is_blocked = Column(Boolean, default=False)

    # Wallet balance in Tomans
    wallet_balance_irr = Column(BigInteger, default=0, nullable=False)

    # Loyalty points
    loyalty_points = Column(Integer, default=0, nullable=False)

    # Customer classification: RETAIL vs WHOLESALE vs VISITOR
    customer_type = Column(
        String(32), default=CustomerType.RETAIL.value, nullable=False
    )

    # Origin / Provenance
    user_source = Column(String(32), default="TELEGRAM", nullable=True)

    # Referral & Affiliate
    referral_code = Column(String(32), unique=True, index=True, nullable=True)
    referrer_id = Column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    created_at = Column(
        DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
    )

    orders = relationship("Order", back_populates="user", cascade="all, delete-orphan")
    wallet_transactions = relationship(
        "WalletTransaction", back_populates="user", cascade="all, delete-orphan"
    )
    referrer = relationship("User", remote_side=[id], backref="referrals")
    reviews = relationship(
        "Review", back_populates="user", cascade="all, delete-orphan"
    )

    @property
    def is_wholesale(self) -> bool:
        return str(self.customer_type).upper() == CustomerType.WHOLESALE.value

    @property
    def is_visitor(self) -> bool:
        return str(self.customer_type).upper() == CustomerType.VISITOR.value

    @property
    def role_title_fa(self) -> str:
        if self.is_wholesale:
            return "همکار / عمده‌فروش"
        elif self.is_visitor:
            return "ویزیتور / بازاریاب"
        return "مشتری عادی"

    @property
    def formatted_wallet_balance(self) -> str:
        return f"{self.wallet_balance_irr:,.0f} تومان"

    def __repr__(self):
        return f"<User(id={self.id}, telegram_id={self.telegram_id}, type={self.customer_type}, wallet={self.wallet_balance_irr})>"
