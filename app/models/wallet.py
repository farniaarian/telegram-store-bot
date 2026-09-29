import enum
from datetime import datetime, timezone
from sqlalchemy import Column, Integer, BigInteger, String, DateTime, ForeignKey
from sqlalchemy.orm import relationship
from sqlalchemy.ext.hybrid import hybrid_property
from app.database import Base

class WalletTransactionType(str, enum.Enum):
    DEPOSIT = "DEPOSIT"                   # شارژ دستی کیف پول توسط ادمین
    WITHDRAW = "WITHDRAW"                 # کسر دستی کیف پول توسط ادمین
    ORDER_PAYMENT = "ORDER_PAYMENT"       # پرداخت تمام یا بخشی از سفارش
    ORDER_REFUND = "ORDER_REFUND"         # برگشت وجه سفارش لغوشده
    AFFILIATE_REWARD = "AFFILIATE_REWARD" # پاداش دعوت زیرمجموعه
    REDEEM_POINTS = "REDEEM_POINTS"       # تبدیل امتیازات به موجودی کیف پول
    REFERRAL_POINTS = "REFERRAL_POINTS"   # امتیاز خرید زیرمجموعه

    @property
    def en_title(self) -> str:
        titles = {
            "DEPOSIT": "➕ Wallet Deposit",
            "WITHDRAW": "➖ Wallet Deduction",
            "ORDER_PAYMENT": "🛒 Order Payment",
            "ORDER_REFUND": "↩️ Order Refund",
            "AFFILIATE_REWARD": "🎁 Referral Bonus",
            "REDEEM_POINTS": "⭐ Points Redeemed",
            "REFERRAL_POINTS": "👥 Referral Order Points",
        }
        return titles.get(self.value, self.value)

    @property
    def fa_title(self) -> str:
        titles = {
            "DEPOSIT": "➕ شارژ کیف پول",
            "WITHDRAW": "➖ کسر موجودی",
            "ORDER_PAYMENT": "🛒 پرداخت سفارش",
            "ORDER_REFUND": "↩️ استرداد وجه",
            "AFFILIATE_REWARD": "🎁 پاداش معرف",
            "REDEEM_POINTS": "⭐ تبدیل امتیاز به اعتبار",
            "REFERRAL_POINTS": "👥 امتیاز خرید زیرمجموعه",
        }
        return titles.get(self.value, self.value)

class WalletTransaction(Base):
    __tablename__ = "wallet_transactions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    amount_irr = Column(BigInteger, nullable=False) # Positive for credit, negative for debit
    balance_after_irr = Column(BigInteger, nullable=False)
    transaction_type = Column(String(32), default=WalletTransactionType.DEPOSIT.value, nullable=False)
    description = Column(String(500), nullable=True)
    order_id = Column(Integer, nullable=True) # Optional related order ID
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

    user = relationship("User", back_populates="wallet_transactions")

    def __init__(self, *args, **kwargs):
        if "tx_type" in kwargs and "transaction_type" not in kwargs:
            kwargs["transaction_type"] = kwargs.pop("tx_type")
        super().__init__(*args, **kwargs)

    @hybrid_property
    def tx_type(self) -> str:
        return self.transaction_type

    @tx_type.setter
    def tx_type(self, value):
        self.transaction_type = value

    @tx_type.expression
    def tx_type(cls):
        return cls.transaction_type

    def __repr__(self):
        return f"<WalletTransaction(id={self.id}, user_id={self.user_id}, amount={self.amount_irr})>"
