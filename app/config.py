from pathlib import Path
from typing import List, Any
from pydantic import Field, AliasChoices, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    # Telegram Bot
    BOT_TOKEN: str = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz1234567"
    TELEGRAM_BOT_USERNAME: str = ""
    TELEGRAM_CLIENT_ID: str = ""
    TELEGRAM_CLIENT_SECRET: str = ""
    ADMIN_IDS: str = Field(
        default="0", validation_alias=AliasChoices("ADMIN_IDS", "ADMIN_IDS_RAW")
    )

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

    # Database & Cache
    DATABASE_URL: str = "sqlite+aiosqlite:///./data/store.db"
    REDIS_URL: str = "redis://redis:6379/0"
    REDIS_PASSWORD: str = "changeme_redis_strong_password"

    # Multi-Instance & Server Deployment
    COMPOSE_PROJECT_NAME: str = "store"

    # Web Admin & Mini App
    WEB_HOST: str = "0.0.0.0"
    WEB_PORT: int = Field(
        default=8000, validation_alias=AliasChoices("WEB_PORT", "APP_PORT", "PORT")
    )
    WEBAPP_URL: str = "http://localhost:8000"
    WEB_ADMIN_USERNAME: str = "admin"
    WEB_ADMIN_PASSWORD: str = "adminpassword123"
    SECRET_KEY: str = "supersecretkey-change-me-in-production-123456789"

    # Storefront, Branding & SEO Settings (100% Variable)
    STORE_NAME: str = Field(
        default="مطبخ جَيْساء",
        validation_alias=AliasChoices("STORE_NAME", "APP_NAME"),
    )
    STORE_SLOGAN: str = (
        "کترینگ غذاهای اصیل ایرانی در عمان | Authentic Persian Catering in Oman"
    )
    STORE_DESCRIPTION: str = "مطبخ جَيْساء - تهیه و ارسال روزانه ناهار اصیل ایرانی با بالاترین کیفیت، زعفران اعلا و بسته‌بندی بهداشتی در مسقط عمان"
    STORE_KEYWORDS: str = "مطبخ جَيْساء, کترینگ عمان, اکل ایرانی مسقط, مطبخ عمانی, Persian Food Oman, Muscat Catering"
    STORE_PHONE: str = "+968 9123 4567"
    STORE_ADDRESS: str = "سلطنة عُمان، مسقط، القرم / الموج"
    STORE_HOURS: str = "السبت إلى الجمعة • ۱۰:۰۰ الی ۱۵:۰۰ (تحویل ظهر ۱۲:۰۰ الی ۱۵:۰۰)"
    STORE_LOGO_URL: str = ""
    STORE_FAVICON_URL: str = ""
    STORE_BRAND_ICON: str = "🍲"
    STORE_THEME_COLOR: str = "#C05621"
    STORE_CURRENCY: str = "OMR"
    STORE_CURRENCY_SYMBOL: str = "ر.ع."
    TELEGRAM_CHANNEL: str = ""
    TELEGRAM_SUPPORT: str = "@JeesaKitchenSupport"
    INSTAGRAM_ID: str = "jeesa.kitchen"
    BOT_WELCOME_MESSAGE: str = (
        "أهلاً وسهلاً بكم في مطبخ جَيْساء 🇴🇲🍲\nبه کترینگ مطبخ جَيْساء در مسقط خوش آمدید."
    )
    STOREFRONT_DOMAIN: str = ""  # e.g. "shop.yourdomain.com"
    ADMIN_DOMAIN: str = ""  # e.g. "bot.yourdomain.com"
    STOREFRONT_URL: str = ""  # e.g. "https://shop.yourdomain.com"

    # Pricing & Currency
    DEFAULT_USD_RATE: float = 93000.0
    DEFAULT_AED_RATE: float = 26000.0
    DEFAULT_PRICING_BASE_CURRENCY: str = Field(
        default="USD",
        validation_alias=AliasChoices(
            "DEFAULT_PRICING_BASE_CURRENCY", "PRICING_BASE_CURRENCY"
        ),
    )  # "USD" or "AED"
    DEFAULT_AUTO_UPDATE_PRICES: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "DEFAULT_AUTO_UPDATE_PRICES", "AUTO_UPDATE_PRICES"
        ),
    )
    DEFAULT_RATE_CHANGE_THRESHOLD: float = Field(
        default=0.0,
        validation_alias=AliasChoices(
            "DEFAULT_RATE_CHANGE_THRESHOLD", "RATE_CHANGE_THRESHOLD"
        ),
    )  # Min price delta in Tomans to trigger repricing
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

    # Crypto Payment Gateway (Automated via OxaPay / NowPayments)
    OXAPAY_API_KEY: str = ""
    NOWPAYMENTS_API_KEY: str = ""
    NOWPAYMENTS_IPN_SECRET: str = ""
    CRYPTO_GATEWAY_PROVIDER: str = "OXAPAY"  # "OXAPAY" or "NOWPAYMENTS"

    # Bank SMS Auto-Verification (Iranian Shetab Card-to-Card)
    BANK_SMS_AUTO_VERIFY_ENABLED: bool = True
    BANK_SMS_WEBHOOK_SECRET: str = "sms-secret-token-change-in-production"
    BANK_SMS_MATCH_WINDOW_MINUTES: int = 60

    # Paths
    UPLOAD_DIR: Path = BASE_DIR / "uploads"
    DATA_DIR: Path = BASE_DIR / "data"

    @model_validator(mode="before")
    @classmethod
    def resolve_port_aliases(cls, data: Any) -> Any:
        if isinstance(data, dict):
            for k in ("APP_PORT", "PORT"):
                if k in data and data[k] is not None:
                    data["WEB_PORT"] = int(data[k])
                    break
        return data

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"), env_file_encoding="utf-8", extra="ignore"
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
    def telegram_bot_id(self) -> str:
        if self.TELEGRAM_CLIENT_ID:
            return str(self.TELEGRAM_CLIENT_ID).strip()
        if self.BOT_TOKEN and ":" in self.BOT_TOKEN:
            bid = self.BOT_TOKEN.split(":")[0].strip()
            if bid and bid != "1234567890":
                return bid
        return "8825070843"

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
(settings.UPLOAD_DIR / "branding").mkdir(parents=True, exist_ok=True)
settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
