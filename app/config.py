import os
from pathlib import Path
from typing import List
from pydantic import Field, AliasChoices
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent

class Settings(BaseSettings):
    # Telegram Bot
    BOT_TOKEN: str = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz1234567"
    ADMIN_IDS: str = Field(default="0", validation_alias=AliasChoices("ADMIN_IDS", "ADMIN_IDS_RAW"))
    
    # Supergroup Forum Topics
    SUPERGROUP_ID: int = 0
    TOPIC_ORDERS_ID: int = 0
    TOPIC_RECEIPTS_ID: int = 0
    TOPIC_INVENTORY_ID: int = 0
    TOPIC_ACTIVE_ORDERS_ID: int = 0
    TOPIC_BACKUPS_ID: int = 0
    TOPIC_USERS_ID: int = 0

    # Affiliate & Referral Settings
    DEFAULT_REFERRAL_REWARD_PERCENT: float = 5.0
    DEFAULT_REFERRAL_ORDER_LIMIT: int = 1

    # Database
    DATABASE_URL: str = "sqlite+aiosqlite:///./data/store.db"

    # Web Admin & Mini App
    WEB_HOST: str = "0.0.0.0"
    WEB_PORT: int = 8000
    WEBAPP_URL: str = "http://localhost:8000"
    WEB_ADMIN_USERNAME: str = "admin"
    WEB_ADMIN_PASSWORD: str = "adminpassword123"
    SECRET_KEY: str = "supersecretkey-change-me-in-production-123456789"

    # Storefront & SEO Settings
    STORE_NAME: str = "پت شاپ آنلاین مانلی"
    STORE_DESCRIPTION: str = "مرکز تخصصی خوراک و ملزومات سگ و گربه با تضمین اصالت کالا و ارسال سریع"
    STORE_PHONE: str = "021-12345678"
    STORE_ADDRESS: str = "تهران، خیابان ولیعصر"
    STOREFRONT_DOMAIN: str = ""   # e.g. "shop.maneli.pet" or "maneli.pet"
    ADMIN_DOMAIN: str = ""        # e.g. "bot.maneli.pet"
    STOREFRONT_URL: str = ""      # e.g. "https://shop.maneli.pet"

    # Pricing & Currency
    DEFAULT_USD_RATE: float = 93000.0
    DEFAULT_MARGIN_PERCENT: float = 15.0
    DEFAULT_FIXED_FEE: float = 20000.0
    DAILY_UPDATE_HOUR: int = 9
    DAILY_UPDATE_MINUTE: int = 30

    # WooCommerce Integration
    WOOCOMMERCE_ENABLED: bool = False
    WOOCOMMERCE_URL: str = ""
    WOOCOMMERCE_CONSUMER_KEY: str = ""
    WOOCOMMERCE_CONSUMER_SECRET: str = ""
    WOOCOMMERCE_SYNC_PRICES_TO_WC: bool = True
    WOOCOMMERCE_USD_META_KEY: str = "_usd_price"
    WOOCOMMERCE_WEBHOOK_SECRET: str = ""

    # Paths
    UPLOAD_DIR: Path = BASE_DIR / "uploads"
    DATA_DIR: Path = BASE_DIR / "data"

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore"
    )

    @property
    def admin_ids(self) -> List[int]:
        ids = []
        for x in self.ADMIN_IDS.split(","):
            x = x.strip()
            if x.isdigit():
                ids.append(int(x))
        return ids

    @property
    def ADMIN_IDS_RAW(self) -> str:
        return self.ADMIN_IDS

    @property
    def clean_webapp_url(self) -> str:
        url = self.WEBAPP_URL.strip().rstrip("/")
        if not url.endswith("/webapp"):
            url = f"{url}/webapp"
        return url

settings = Settings()

# Ensure directories exist
settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
(settings.UPLOAD_DIR / "products").mkdir(parents=True, exist_ok=True)
(settings.UPLOAD_DIR / "receipts").mkdir(parents=True, exist_ok=True)
settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
