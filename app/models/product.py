from datetime import datetime, timezone
from sqlalchemy import Column, Integer, BigInteger, Float, String, Text, Boolean, DateTime, ForeignKey
from sqlalchemy.orm import relationship
from app.database import Base

class Category(Base):
    __tablename__ = "categories"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(128), unique=True, nullable=False)
    description = Column(String(255), nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

    products = relationship("Product", back_populates="category", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Category(id={self.id}, name={self.name})>"

class Brand(Base):
    __tablename__ = "brands"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(128), unique=True, nullable=False)
    slug = Column(String(128), unique=True, nullable=False, index=True)
    logo_url = Column(String(500), nullable=True)
    description = Column(String(255), nullable=True)
    is_active = Column(Boolean, default=True)
    is_featured = Column(Boolean, default=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

    def __repr__(self):
        return f"<Brand(id={self.id}, name={self.name})>"

class ProductVariation(Base):
    __tablename__ = "product_variations"

    id = Column(Integer, primary_key=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    wc_variation_id = Column(Integer, nullable=True, unique=True, index=True)

    title = Column(String(128), nullable=False) # e.g. "۲ کیلوگرم" or "طعم مرغ - ۵ کیلو"
    sku = Column(String(64), nullable=True, index=True)
    attributes_json = Column(Text, nullable=True) # JSON dict e.g. {"وزن": "۲ کیلوگرم"}

    base_price_usd = Column(Float, nullable=True)
    fixed_price_irr = Column(BigInteger, nullable=True)
    current_price_irr = Column(BigInteger, nullable=False, default=0)

    # Custom margin & fee (overrides global if set)
    custom_margin_percent = Column(Float, nullable=True)
    custom_fixed_fee = Column(BigInteger, nullable=True)

    wholesale_price_usd = Column(Float, nullable=True)
    wholesale_price_irr = Column(BigInteger, nullable=True)
    min_wholesale_quantity = Column(Integer, default=1, nullable=False)

    # Visitor pricing
    visitor_price_usd = Column(Float, nullable=True)
    visitor_price_irr = Column(BigInteger, nullable=True)

    stock_quantity = Column(Integer, default=0, nullable=False)
    is_active = Column(Boolean, default=True)

    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None), onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

    def __init__(self, **kwargs):
        if "price" in kwargs:
            p = kwargs.pop("price")
            if "current_price_irr" not in kwargs:
                kwargs["current_price_irr"] = int(p)
            if "base_price_usd" not in kwargs:
                kwargs["base_price_usd"] = float(p) / 100.0 if p > 1000 else float(p)
        super().__init__(**kwargs)

    product = relationship("Product", back_populates="variations")
    order_items = relationship("OrderItem", back_populates="variation")

    @property
    def is_in_stock(self) -> bool:
        return (self.stock_quantity or 0) > 0

    @property
    def price_usd(self) -> float:
        if self.base_price_usd and self.base_price_usd > 0:
            return float(self.base_price_usd)
        if self.current_price_irr and self.current_price_irr > 0:
            return round(float(self.current_price_irr) / 100.0, 2)
        return 0.0

    @property
    def price_eur(self) -> float:
        return round(self.price_usd * 0.92, 2)

    @property
    def formatted_price_usd(self) -> str:
        return f"${self.price_usd:,.2f}"

    @property
    def formatted_price_eur(self) -> str:
        return f"€{self.price_eur:,.2f}"

    @property
    def formatted_price(self) -> str:
        return self.formatted_price_usd

    def get_effective_price(self, is_wholesale: bool = False, is_visitor: bool = False, quantity: int = 1) -> int:
        if is_visitor and self.visitor_price_irr and self.visitor_price_irr > 0:
            return self.visitor_price_irr
        if is_wholesale and self.wholesale_price_irr and self.wholesale_price_irr > 0:
            return self.wholesale_price_irr
        if self.wholesale_price_irr and self.wholesale_price_irr > 0:
            min_q = self.min_wholesale_quantity or 0
            if min_q > 1 and quantity >= min_q:
                return self.wholesale_price_irr
        if self.current_price_irr and self.current_price_irr > 0:
            return self.current_price_irr
        if self.base_price_usd and self.base_price_usd > 0:
            return int(round(self.base_price_usd * 100))
        return 0

    def __repr__(self):
        return f"<ProductVariation(id={self.id}, title={self.title}, price=${self.price_usd:,.2f}, stock={self.stock_quantity})>"

class Product(Base):
    __tablename__ = "products"

    id = Column(Integer, primary_key=True, index=True)
    category_id = Column(Integer, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True)
    title = Column(String(255), nullable=False)
    brand = Column(String(128), nullable=True, index=True) # e.g. رویال کنین، رفلکس، جوزرا، جیم‌کت
    tags = Column(String(255), nullable=True, index=True)   # e.g. غذای_خشک, عقیم_شده, پرفروش, کیتن
    description = Column(Text, nullable=True)

    # Product Type: "simple" or "variable"
    product_type = Column(String(32), default="simple", nullable=False)
    attributes_definition = Column(Text, nullable=True) # JSON e.g. [{"name": "وزن", "options": ["۲ کیلو", "۱۰ کیلو"]}]

    # Pricing fields
    base_price_usd = Column(Float, nullable=True)  # E.g. 19.99 USD
    fixed_price_irr = Column(BigInteger, nullable=True)  # Manual Toman price override
    current_price_irr = Column(
        BigInteger, nullable=False, default=0
    )  # Final price in Tomans
    compare_at_price_irr = Column(
        BigInteger, nullable=True
    )  # Original price before discount (قیمت قبل از تخفیف)
    special_sale_until = Column(
        DateTime, nullable=True
    )  # Limited-time flash sale end time (پایان حراج ویژه)
    sale_starts_at = Column(
        DateTime, nullable=True
    )  # Countdown to sale launch (زمان شروع فروش)

    # Custom margin & fee (overrides global if set)
    custom_margin_percent = Column(Float, nullable=True)
    custom_fixed_fee = Column(BigInteger, nullable=True)

    # Wholesale pricing
    wholesale_price_usd = Column(Float, nullable=True)
    wholesale_price_irr = Column(BigInteger, nullable=True)
    min_wholesale_quantity = Column(Integer, default=1, nullable=False)

    # Visitor pricing
    visitor_price_usd = Column(Float, nullable=True)
    visitor_price_irr = Column(BigInteger, nullable=True)

    # Inventory fields
    stock_quantity = Column(Integer, default=0, nullable=False)
    low_stock_threshold = Column(Integer, default=3, nullable=False)

    image_url = Column(String(500), nullable=True)
    is_active = Column(Boolean, default=True)
    is_catalog = Column(Boolean, default=False, nullable=False, index=True)

    # WooCommerce Integration
    wc_product_id = Column(Integer, nullable=True, unique=True, index=True)
    wc_sku = Column(String(64), nullable=True, index=True)
    wc_sync_at = Column(DateTime, nullable=True)

    # Telegram Channel Publishing Integration
    is_channel_posted = Column(Boolean, default=False, nullable=False, index=True)
    channel_posted_at = Column(DateTime, nullable=True)
    channel_message_id = Column(BigInteger, nullable=True)

    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None), onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

    def __init__(self, **kwargs):
        if "price" in kwargs:
            p = kwargs.pop("price")
            if "current_price_irr" not in kwargs:
                kwargs["current_price_irr"] = int(p)
            if "base_price_usd" not in kwargs:
                kwargs["base_price_usd"] = float(p) / 100.0 if p > 1000 else float(p)
        super().__init__(**kwargs)

    category = relationship("Category", back_populates="products")
    order_items = relationship("OrderItem", back_populates="product")
    variations = relationship("ProductVariation", back_populates="product", cascade="all, delete-orphan", lazy="selectin")
    reviews = relationship("Review", back_populates="product", cascade="all, delete-orphan")

    @property
    def display_image_url(self) -> str:
        if not self.image_url:
            return "/static/images/default-product.png"
        img = str(self.image_url).strip()
        if (
            img.startswith("http://")
            or img.startswith("https://")
            or img.startswith("/")
        ):
            return img
        import os

        filename = os.path.basename(img)
        return f"/uploads/products/{filename}"

    @property
    def is_variable(self) -> bool:
        return self.product_type == "variable"

    @property
    def min_price_irr(self) -> int:
        if self.is_variable and self.variations:
            active_vars = [v for v in self.variations if v.is_active and (v.current_price_irr or 0) > 0]
            if active_vars:
                return min(v.current_price_irr or 0 for v in active_vars)
        return self.current_price_irr or 0

    @property
    def max_price_irr(self) -> int:
        if self.is_variable and self.variations:
            active_vars = [v for v in self.variations if v.is_active and (v.current_price_irr or 0) > 0]
            if active_vars:
                return max(v.current_price_irr or 0 for v in active_vars)
        return self.current_price_irr or 0

    @property
    def total_stock(self) -> int:
        if self.is_variable and self.variations:
            return sum((v.stock_quantity or 0) for v in self.variations if v.is_active)
        return self.stock_quantity or 0

    @property
    def variations_dict(self) -> list:
        if not self.variations:
            return []
        return [
            {
                "id": v.id,
                "title": v.title,
                "base_price_usd": v.base_price_usd,
                "fixed_price_irr": v.fixed_price_irr,
                "current_price_irr": v.current_price_irr,
                "custom_margin_percent": v.custom_margin_percent,
                "custom_fixed_fee": v.custom_fixed_fee,
                "wholesale_price_usd": v.wholesale_price_usd,
                "wholesale_price_irr": v.wholesale_price_irr,
                "visitor_price_usd": getattr(v, "visitor_price_usd", None),
                "visitor_price_irr": getattr(v, "visitor_price_irr", None),
                "min_wholesale_quantity": v.min_wholesale_quantity,
                "stock_quantity": v.stock_quantity,
                "is_active": v.is_active
            }
            for v in self.variations
        ]

    @property
    def price_usd(self) -> float:
        if self.base_price_usd and self.base_price_usd > 0:
            return float(self.base_price_usd)
        if self.current_price_irr and self.current_price_irr > 0:
            return round(float(self.current_price_irr) / 100.0, 2)
        return 0.0

    @property
    def price_eur(self) -> float:
        return round(self.price_usd * 0.92, 2)

    @property
    def formatted_price_usd(self) -> str:
        return f"${self.price_usd:,.2f}"

    @property
    def formatted_price_eur(self) -> str:
        return f"€{self.price_eur:,.2f}"

    @property
    def formatted_price(self) -> str:
        return self.formatted_price_usd

    def get_effective_price(self, is_wholesale: bool = False, is_visitor: bool = False, quantity: int = 1) -> int:
        if is_visitor and self.visitor_price_irr and self.visitor_price_irr > 0:
            return self.visitor_price_irr
        if is_wholesale and self.wholesale_price_irr and self.wholesale_price_irr > 0:
            return self.wholesale_price_irr
        if self.wholesale_price_irr and self.wholesale_price_irr > 0:
            min_q = self.min_wholesale_quantity or 0
            if min_q > 1 and quantity >= min_q:
                return self.wholesale_price_irr
        if self.current_price_irr and self.current_price_irr > 0:
            return self.current_price_irr
        if self.base_price_usd and self.base_price_usd > 0:
            return int(round(self.base_price_usd * 100))
        return 0

    @property
    def is_in_stock(self) -> bool:
        if self.is_variable and self.variations:
            return self.total_stock > 0
        return self.stock_quantity > 0

    @property
    def is_low_stock(self) -> bool:
        stock = self.total_stock if self.is_variable else self.stock_quantity
        return 0 < stock <= self.low_stock_threshold

    @property
    def discount_percent(self) -> int:
        """Calculates discount percentage if compare_at_price_irr > current_price_irr"""
        effective = self.current_price_irr or 0
        original = self.compare_at_price_irr or 0
        if original > effective and effective > 0:
            return int(round(((original - effective) / original) * 100))
        return 0

    @property
    def has_discount(self) -> bool:
        return self.discount_percent > 0

    @property
    def is_sale_upcoming(self) -> bool:
        """True if countdown to sale launch is still in the future"""
        if self.sale_starts_at:
            from datetime import datetime, timezone
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            return self.sale_starts_at > now
        return False

    @property
    def is_special_sale_active(self) -> bool:
        """True if product is on flash/special sale right now"""
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if self.sale_starts_at and self.sale_starts_at > now:
            return False
        if self.special_sale_until:
            return self.special_sale_until > now
        return self.has_discount

    def __repr__(self):
        return f"<Product(id={self.id}, title={self.title}, type={self.product_type}, price=${self.price_usd:,.2f}, stock={self.total_stock})>"
