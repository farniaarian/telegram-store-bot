from datetime import datetime
from sqlalchemy import Column, Integer, BigInteger, Float, String, Text, Boolean, DateTime, ForeignKey
from sqlalchemy.orm import relationship
from app.database import Base

class Category(Base):
    __tablename__ = "categories"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(128), unique=True, nullable=False)
    description = Column(String(255), nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    products = relationship("Product", back_populates="category", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Category(id={self.id}, name={self.name})>"

class Product(Base):
    __tablename__ = "products"

    id = Column(Integer, primary_key=True, index=True)
    category_id = Column(Integer, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True)
    title = Column(String(255), nullable=False)
    brand = Column(String(128), nullable=True, index=True) # e.g. رویال کنین، رفلکس، جوزرا، جیم‌کت
    tags = Column(String(255), nullable=True, index=True)   # e.g. غذای_خشک, عقیم_شده, پرفروش, کیتن
    description = Column(Text, nullable=True)
    
    # Pricing fields
    base_price_usd = Column(Float, nullable=True)     # E.g. 19.99 USD
    fixed_price_irr = Column(BigInteger, nullable=True) # Manual Toman price override
    current_price_irr = Column(BigInteger, nullable=False, default=0) # Final price in Tomans

    # Inventory fields
    stock_quantity = Column(Integer, default=0, nullable=False)
    low_stock_threshold = Column(Integer, default=3, nullable=False)

    image_url = Column(String(500), nullable=True)
    is_active = Column(Boolean, default=True)

    # WooCommerce Integration
    wc_product_id = Column(Integer, nullable=True, unique=True, index=True)
    wc_sku = Column(String(64), nullable=True, index=True)
    wc_sync_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    category = relationship("Category", back_populates="products")
    order_items = relationship("OrderItem", back_populates="product")

    @property
    def is_in_stock(self) -> bool:
        return self.stock_quantity > 0

    @property
    def is_low_stock(self) -> bool:
        return 0 < self.stock_quantity <= self.low_stock_threshold

    def __repr__(self):
        return f"<Product(id={self.id}, title={self.title}, price={self.current_price_irr} Toman, stock={self.stock_quantity})>"
