import enum
from typing import Optional
from datetime import datetime, timezone
from sqlalchemy import (
    Column,
    Integer,
    BigInteger,
    String,
    Text,
    DateTime,
    ForeignKey,
    Float,
    Boolean,
)
from sqlalchemy.orm import relationship
from app.database import Base


class OrderStatus(str, enum.Enum):
    INQUIRY = "INQUIRY"  # استعلام قیمت (حالت کاتالوگ)
    PENDING_PAYMENT = "PENDING_PAYMENT"  # در انتظار پرداخت و ارسال فیش
    PENDING_APPROVAL = "PENDING_APPROVAL"  # فیش ارسال شده، در انتظار تایید ادمین
    APPROVED = "APPROVED"  # تایید شده (پرداخت تایید شد)
    PROCESSING = "PROCESSING"  # در حال آماده‌سازی و پردازش بسته
    SHIPPED = "SHIPPED"  # مرسوله تحویل پست/پیک/آماده تحویل شد
    REJECTED = "REJECTED"  # فیش یا سفارش رد شد
    CANCELLED = "CANCELLED"  # لغو شده توسط کاربر یا سیستم

    @property
    def fa_title(self) -> str:
        titles = {
            "INQUIRY": "📩 استعلام قیمت (کاتالوگ)",
            "PENDING_PAYMENT": "⏳ در انتظار واریز",
            "PENDING_APPROVAL": "🧾 فیش ارسال شده (در انتظار بررسی)",
            "APPROVED": "✅ تایید شده (پرداخت تایید شد)",
            "PROCESSING": "📦 در حال آماده‌سازی و بسته‌بندی",
            "SHIPPED": "🚚 تحویل پست / ارسال شده",
            "REJECTED": "❌ فیش نامعتبر (رد شده)",
            "CANCELLED": "🚫 لغو شده",
        }
        return titles.get(self.value, self.value)


class Order(Base):
    __tablename__ = "orders"

    id = Column(Integer, primary_key=True, index=True)
    order_number = Column(String(32), unique=True, index=True, nullable=False)

    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    bank_card_id = Column(
        Integer, ForeignKey("bank_cards.id", ondelete="SET NULL"), nullable=True
    )

    total_amount_irr = Column(
        BigInteger, nullable=False, default=0
    )  # Final total (items + shipping - discount - wallet)
    items_total_irr = Column(
        BigInteger, nullable=False, default=0
    )  # Total of products only
    shipping_cost_irr = Column(BigInteger, nullable=False, default=0)  # Shipping cost
    shipping_method_id = Column(
        Integer, ForeignKey("shipping_methods.id", ondelete="SET NULL"), nullable=True
    )
    shipping_method_title = Column(String(128), nullable=True)

    # Wallet & Discount Coupon
    wallet_paid_amount_irr = Column(BigInteger, default=0, nullable=False)
    coupon_id = Column(
        Integer, ForeignKey("coupons.id", ondelete="SET NULL"), nullable=True
    )
    coupon_code = Column(String(64), nullable=True)
    discount_amount_irr = Column(BigInteger, default=0, nullable=False)

    # Wholesale order flag
    is_wholesale = Column(Boolean, default=False, nullable=False)
    is_inventory_deducted = Column(Boolean, default=False, nullable=False)

    # Multi-currency & Payment Gateway fields
    currency = Column(String(8), default="IRT", nullable=False)  # "IRT", "USD", "EUR"
    payment_gateway_type = Column(
        String(32), default="IRANIAN_CARD", nullable=False
    )  # "IRANIAN_CARD", "PAYPAL", "VISA", "MASTERCARD", "CRYPTO_WALLET", "CRYPTO_AUTOMATED"
    payment_account_identifier = Column(
        String(255), nullable=True
    )  # Assigned card number, PayPal email, or Crypto wallet
    total_amount_currency = Column(
        Float, default=0.0, nullable=False
    )  # Amount in selected currency (e.g. 50.00 USD)
    crypto_txid = Column(
        String(255), nullable=True
    )  # Blockchain TXID / Hash or Gateway TrackID
    crypto_amount = Column(
        Float, default=0.0, nullable=True
    )  # Amount in Crypto token (e.g. 15.5 USDT)
    payment_delta_irr = Column(
        BigInteger, default=0, nullable=False
    )  # Unique Toman suffix delta for SMS matching (e.g. 37 Tomans)

    status = Column(
        String(32), default=OrderStatus.PENDING_PAYMENT.value, nullable=False
    )

    # Receipt information
    receipt_image_url = Column(String(500), nullable=True)
    receipt_telegram_file_id = Column(String(255), nullable=True)
    supergroup_message_id = Column(
        BigInteger, nullable=True
    )  # Message ID in Supergroup topic for live editing

    # Shipping details
    shipping_full_name = Column(String(128), nullable=True)
    shipping_phone = Column(String(32), nullable=True)
    shipping_address = Column(Text, nullable=True)
    shipping_postal_code = Column(String(32), nullable=True)
    shipping_latitude = Column(
        Float, nullable=True
    )  # موقعیت جغرافیایی تحویل (ویژه پیک)
    shipping_longitude = Column(Float, nullable=True)
    shipping_location_url = Column(
        String(500), nullable=True
    )  # لینک گوگل‌مپ / نشان / بلد
    delivery_shift = Column(
        String(64), default="DAILY_LUNCH_12_15", nullable=True
    )  # شیفت تحویل: ناهار روزانه کترینگ (۱۲ الی ۱۵)
    customer_notes = Column(Text, nullable=True)

    # Admin verification info
    admin_notes = Column(Text, nullable=True)
    reject_reason = Column(String(255), nullable=True)
    approved_by = Column(String(128), nullable=True)
    approved_at = Column(DateTime, nullable=True)

    # Fulfillment / Shipping by group member or admin
    active_orders_message_id = Column(
        BigInteger, nullable=True
    )  # Message ID in Active Orders topic
    shipped_by = Column(
        String(128), nullable=True
    )  # Name of group member or admin who shipped
    shipped_at = Column(DateTime, nullable=True)
    tracking_code = Column(
        String(128), nullable=True
    )  # Postal or delivery tracking code

    # Delivery / Courier / In-person pickup details
    delivery_type = Column(
        String(32), default="POST", nullable=True
    )  # "POST", "COURIER", "IN_PERSON", "CUSTOM"
    courier_phone = Column(String(64), nullable=True)  # شماره تماس راننده / پیک
    courier_name = Column(String(128), nullable=True)  # نام پیک یا شرکت حمل‌ونقل شهری
    pickup_address = Column(Text, nullable=True)  # آدرس محل تحویل حضوری
    pickup_hours = Column(String(128), nullable=True)  # ساعات مراجعه تحویل حضوری
    shipping_note = Column(Text, nullable=True)  # توضیحات تکمیلی ارسال

    # WooCommerce Integration
    wc_order_id = Column(Integer, nullable=True, index=True)

    created_at = Column(
        DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
    )

    user = relationship("User", back_populates="orders")
    bank_card = relationship("BankCard", back_populates="orders")
    shipping_method = relationship("ShippingMethod")
    coupon = relationship("Coupon")
    items = relationship(
        "OrderItem", back_populates="order", cascade="all, delete-orphan"
    )

    @property
    def telegram_id(self) -> Optional[int]:
        """Safely returns associated user's Telegram ID if available."""
        return self.user.telegram_id if self.user else None

    @property
    def resolved_delivery_type(self) -> str:
        """
        Returns the resolved delivery type (POST, COURIER, IN_PERSON).
        Respects custom delivery_type if set, otherwise automatically infers
        it from the customer's chosen shipping_method_title.
        """
        if self.delivery_type and self.delivery_type.strip().upper() in [
            "COURIER",
            "IN_PERSON",
        ]:
            return self.delivery_type.strip().upper()
        if self.shipping_method_title:
            return infer_delivery_type_from_title(self.shipping_method_title)
        return self.delivery_type or "POST"

    def __repr__(self):
        return f"<Order(id={self.id}, number={self.order_number}, total={self.total_amount_irr}, status={self.status})>"


def infer_delivery_type_from_title(title: Optional[str]) -> str:
    """
    Infers delivery type (POST, COURIER, IN_PERSON) from shipping method title.
    """
    if not title:
        return "POST"
    t = title.lower()
    if any(k in t for k in ["پیک", "اسنپ", "تپسی", "الوپیک", "موتور", "courier"]):
        return "COURIER"
    if any(
        k in t for k in ["حضوری", "مراجعه", "فروشگاه", "انبار", "pickup", "in_person"]
    ):
        return "IN_PERSON"
    return "POST"


class OrderItem(Base):
    __tablename__ = "order_items"

    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(
        Integer, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    product_id = Column(
        Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True
    )
    variation_id = Column(
        Integer, ForeignKey("product_variations.id", ondelete="SET NULL"), nullable=True
    )

    product_title = Column(String(255), nullable=False)
    variation_title = Column(String(128), nullable=True)
    quantity = Column(Integer, default=1, nullable=False)
    unit_price_irr = Column(BigInteger, nullable=False, default=0)
    total_price_irr = Column(BigInteger, nullable=False, default=0)
    is_wholesale_price = Column(Boolean, default=False, nullable=False)

    # Catering Meal Schedule: specific day/date this meal is scheduled for
    scheduled_day = Column(String(32), nullable=True)  # e.g. "saturday", "sunday", ...
    scheduled_date = Column(String(32), nullable=True)  # e.g. "2026-11-07"

    order = relationship("Order", back_populates="items")
    product = relationship("Product", back_populates="order_items")
    variation = relationship("ProductVariation", back_populates="order_items")

    @property
    def display_name(self) -> str:
        if self.variation_title:
            return f"{self.product_title} ({self.variation_title})"
        return self.product_title

    def __repr__(self):
        return f"<OrderItem(product={self.display_name}, qty={self.quantity}, total={self.total_price_irr})>"
