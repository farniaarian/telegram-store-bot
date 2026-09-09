from datetime import datetime, timezone
from sqlalchemy import Column, Integer, String, Boolean, DateTime, Text
from sqlalchemy.orm import relationship
from app.database import Base

class BankCard(Base):
    __tablename__ = "bank_cards"

    id = Column(Integer, primary_key=True, index=True)
    gateway_type = Column(String(32), default="STRIPE", nullable=False) # "STRIPE", "PAYPAL", "CRYPTO", "WIRE_TRANSFER"
    currency = Column(String(8), default="USD", nullable=False)               # "USD", "EUR"
    card_number = Column(String(128), unique=True, nullable=False)           # Card number or PayPal Email/ID
    cardholder_name = Column(String(128), nullable=False)
    bank_name = Column(String(64), nullable=False)                           # e.g. بانک ملی, PayPal, Chase Visa, etc.
    iban = Column(String(64), nullable=True)                                 # IBAN or Swift or Note
    instructions = Column(Text, nullable=True)                               # Custom payment note / guide
    assigned_telegram_user = Column(String(128), nullable=True)             # Telegram @username or numerical User ID
    
    is_active = Column(Boolean, default=True, nullable=False)
    usage_count = Column(Integer, default=0, nullable=False)                 # Count of times assigned in Round-Robin
    last_used_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None), onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

    orders = relationship("Order", back_populates="bank_card")

    @property
    def telegram_mention_tag(self) -> str:
        """Return a formatted Telegram mention tag (e.g. @username or HTML link for user ID)."""
        if not self.assigned_telegram_user:
            return ""
        val = str(self.assigned_telegram_user).strip()
        if not val:
            return ""
        if val.startswith("@"):
            return val
        if val.isdigit():
            return f'<a href="tg://user?id={val}">مسئول کارت ({val})</a>'
        if " " not in val:
            return f"@{val}"
        return val

    @property
    def formatted_card_number(self) -> str:
        """Format 16-digit card number with dashes e.g. 6037-9918-1234-5678, or return raw email/id/wallet"""
        if self.gateway_type in ["PAYPAL", "CRYPTO_WALLET", "CRYPTO"]:
            return self.card_number
        clean = "".join(filter(str.isdigit, self.card_number or ""))
        if len(clean) == 16:
            return f"{clean[0:4]}-{clean[4:8]}-{clean[8:12]}-{clean[12:16]}"
        return self.card_number

    @property
    def gateway_title_fa(self) -> str:
        """Human-readable Persian title with icon for the gateway type"""
        mapping = {
            "IRANIAN_CARD": "🇮🇷 کارت به کارت شتاب (تومان)",
            "PAYPAL": "🅿️ حساب پی‌پال (PayPal)",
            "VISA": "💳 ویزا کارت (Visa Card)",
            "MASTERCARD": "💳 مسترکارت (MasterCard)",
            "CRYPTO_WALLET": "💎 کیف‌پول رمزارز (Crypto / USDT)",
            "CRYPTO": "💎 کیف‌پول رمزارز (Crypto / USDT)",
            "STRIPE": "💳 کارت اعتباری استرایپ (Stripe)",
            "WIRE_TRANSFER": "🏦 حواله بانکی / SEPA",
        }
        return mapping.get(self.gateway_type, self.gateway_type)

    def __repr__(self):
        return f"<PaymentAccount(id={self.id}, type={self.gateway_type}, bank={self.bank_name}, owner={self.cardholder_name}, usage={self.usage_count})>"
