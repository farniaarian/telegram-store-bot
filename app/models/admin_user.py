import json
from datetime import datetime, timezone
from typing import Set
from sqlalchemy import Column, Integer, String, Boolean, DateTime, Text
from app.database import Base


class AdminRole:
    DEVELOPER = "DEVELOPER"
    STORE_MANAGER = "STORE_MANAGER"
    ACCOUNTANT = "ACCOUNTANT"
    FULFILLMENT = "FULFILLMENT"
    CUSTOM = "CUSTOM"

    TITLES = {
        DEVELOPER: "🛠️ مدیر ارشد و توسعه‌دهنده (Developer)",
        STORE_MANAGER: "🏪 مدیر فروشگاه (Store Manager)",
        ACCOUNTANT: "💰 حسابدار و امور مالی (Accountant)",
        FULFILLMENT: "📦 مسئول انبار و ارسال (Fulfillment)",
        CUSTOM: "⚙️ دسترسی سفارشی (Custom)",
    }

    ROLE_PERMISSIONS = {
        DEVELOPER: {
            "dashboard",
            "products",
            "products_view",
            "orders",
            "orders_edit_shipping",
            "receipts",
            "users",
            "cards",
            "shipping",
            "coupons",
            "broadcast",
            "settings",
            "woocommerce",
            "admins",
            "channel",
            "reviews",
            "tickets",
            "storefront",
        },
        STORE_MANAGER: {
            "dashboard",
            "products",
            "products_view",
            "orders",
            "orders_edit_shipping",
            "receipts",
            "users",
            "cards",
            "shipping",
            "coupons",
            "broadcast",
            "channel",
            "reviews",
            "tickets",
            "storefront",
        },
        ACCOUNTANT: {"dashboard", "orders", "receipts", "cards", "coupons"},
        FULFILLMENT: {"orders", "orders_edit_shipping", "products_view"},
        CUSTOM: set(),
    }


class AdminUser(Base):
    __tablename__ = "admin_users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(64), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    full_name = Column(String(128), nullable=False)
    role = Column(String(32), default=AdminRole.STORE_MANAGER, nullable=False)
    permissions_json = Column(Text, default="[]", nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)

    last_login_at = Column(DateTime, nullable=True)
    created_at = Column(
        DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
    )

    @property
    def is_developer(self) -> bool:
        return self.role == AdminRole.DEVELOPER

    @property
    def permissions_set(self) -> Set[str]:
        """Returns set of all permissions granted to this admin (role default + custom)."""
        if self.is_developer:
            return AdminRole.ROLE_PERMISSIONS[AdminRole.DEVELOPER]

        base_perms = set(AdminRole.ROLE_PERMISSIONS.get(self.role, set()))
        try:
            custom_perms = set(json.loads(self.permissions_json or "[]"))
            base_perms.update(custom_perms)
        except Exception:
            pass
        return base_perms

    def has_permission(self, perm: str) -> bool:
        """Check if admin has a specific permission."""
        if not self.is_active:
            return False
        if self.is_developer:
            return True
        return perm in self.permissions_set

    @property
    def role_title_fa(self) -> str:
        return AdminRole.TITLES.get(self.role, self.role)

    def __str__(self) -> str:
        return self.username

    def __repr__(self) -> str:
        return f"<AdminUser(id={self.id}, username='{self.username}', role='{self.role}', active={self.is_active})>"
