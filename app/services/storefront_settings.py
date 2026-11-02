import logging
from typing import Dict, Any, Optional
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.setting import AppSetting
from app.services.cache import cache_get, cache_set, cache_delete

logger = logging.getLogger("store_bot.storefront_settings")

CACHE_KEY_STOREFRONT = "storefront_dynamic_settings"

DEFAULT_STOREFRONT_CONFIG: Dict[str, str] = {
    # Brand & Identity (100% Variable)
    "store_name": getattr(settings, "STORE_NAME", "فروشگاه آنلاین") or "فروشگاه آنلاین",
    "store_slogan": getattr(
        settings, "STORE_SLOGAN", "تضمین ۱۰۰٪ اصالت کالا و ارسال سریع به سراسر کشور"
    ),
    "store_description": getattr(
        settings,
        "STORE_DESCRIPTION",
        "مرجع تخصصی خرید آنلاین کالا با ضمانت اصالت و ارسال سریع",
    ),
    "store_keywords": getattr(
        settings,
        "STORE_KEYWORDS",
        "فروشگاه آنلاین, خرید اینترنتی, فروشگاه تلگرام, سفارش آنلاین",
    ),
    "store_phone": getattr(settings, "STORE_PHONE", "021-12345678"),
    "store_address": getattr(settings, "STORE_ADDRESS", "تهران، خیابان ولیعصر"),
    "store_hours": getattr(
        settings, "STORE_HOURS", "شنبه تا پنجشنبه ۹ الی ۲۱ • جمعه‌ها ۱۰ الی ۱۶"
    ),
    "store_logo_url": getattr(settings, "STORE_LOGO_URL", ""),
    "store_favicon_url": getattr(settings, "STORE_FAVICON_URL", ""),
    "brand_logo_icon": getattr(settings, "STORE_BRAND_ICON", "🛍️"),
    "store_theme_color": getattr(settings, "STORE_THEME_COLOR", "#f59e0b"),
    "telegram_channel": getattr(settings, "TELEGRAM_CHANNEL", ""),
    "telegram_support": getattr(settings, "TELEGRAM_SUPPORT", ""),
    "instagram_id": getattr(settings, "INSTAGRAM_ID", ""),
    "storefront_domain": getattr(settings, "STOREFRONT_DOMAIN", "") or "",
    "storefront_url": getattr(settings, "STOREFRONT_URL", "") or "",
    # Currency
    "currency": getattr(settings, "STORE_CURRENCY", "IRT"),
    "currency_symbol": getattr(settings, "STORE_CURRENCY_SYMBOL", "تومان"),
    # Telegram Bot
    "bot_welcome_message": getattr(settings, "BOT_WELCOME_MESSAGE", ""),
    # Hero Banner
    "hero_badge": "🇴🇲 نكهات أصيلة • طعم اصیل غذای خانگی ایرانی در مسقط",
    "hero_title": "مطبخ جَيْساء | منوی هفتگی ناهار اصیل ایرانی در عمان",
    "hero_subtitle": "پخت روزانه با گوشت تازه، برنج ممتاز و زعفران اعلا • سفارش روزانه یا رزرو برای کل هفته با تحویل گرم پیک در مسقط",
    "hero_cta_primary_text": "🍲 مشاهده منوی هفتگی و ثبت سفارش",
    "hero_cta_primary_link": "/products",
    "hero_cta_secondary_text": "✨ غذاهای پرطرفدار",
    "hero_cta_secondary_link": "/products?sort=popular",
    "hero_image_url": "",
    # Top Announcement Bar
    "announcement_enabled": "true",
    "announcement_text": "✨ ارسال روزانه ناهار گرم در سراسر مسقط (۱۲:۰۰ الی ۱۵:۰۰) • امکان رزرو سفارش برای روزهای آینده و کل هفته",
    "announcement_link": "",
    # Flash Sale / Limited-Time Special Offer (فروش ویژه و حراج زمان‌دار)
    "flash_sale_enabled": "false",
    "flash_sale_title": "پیشنهاد ویژه سرآشپز 🔥",
    "flash_sale_subtitle": "ظرفیت محدود پخت روزانه غذای ویژه امروز",
    "flash_sale_end_time": "2026-11-15T23:59:59",
    "flash_sale_discount_label": "تخفیف ویژه روز",
    "flash_sale_badge": "پیشنهاد روز",
    # Sale Launch Countdown (شمارنده شروع فروش)
    "countdown_enabled": "false",
    "countdown_title": "شمارنده شروع رزرو منوی هفته آینده ⏳",
    "countdown_target_time": "2026-11-08T10:00:00",
    "countdown_badge": "به زودی",
    # Value Props / Features
    "feature_1_title": "طعم اصیل و مواد اولیه تازه",
    "feature_1_desc": "پخت روزانه با گوشت گرم، زعفران قائنات اعلا و برنج درجه یک بدون مواد نگهدارنده",
    "feature_2_title": "تحویل گرم و به‌موقع در مسقط",
    "feature_2_desc": "ارسال با ظروف بهداشتی پلمپ در بازه ناهار (۱۲ الی ۱۵) درب منزل یا محل کار شما",
    "feature_3_title": "برنامه‌ریزی و رزرو منوی هفتگی",
    "feature_3_desc": "امکان انتخاب غذاهای متفاوت برای هر روز از هفته و تسویه یکجا در یک سفارش",
    "feature_4_title": "پشتیبانی ۳ زبانه (عربی، انگلیسی، فارسی)",
    "feature_4_desc": "پاسخگویی سریع کارشناسان برای سفارش‌های روزمره، مهمانی‌ها و کترینگ شرکتی",
    # Footer
    "footer_about_text": "مطبخ جَيْساء (Matbakh Jeesa) - کترینگ تخصصی و پخت روزانه غذاهای اصیل خانگی ایرانی در مسقط عمان. تضمین کیفیت، بهداشت و اصالت طعم.",
    "footer_copyright": "© مطبخ جَيْساء (Matbakh Jeesa) • جمیع الحقوق محفوظة • تمامی حقوق محفوظ است.",
    # Trust Badges & Enamad
    "trust_badges_enabled": "false",
    "trust_badges_title": "نماد اعتماد و مجوزها",
    "enamad_code": "",
    "samandehi_code": "",
    "custom_trust_html": "",
    "trust_security_text": "",
}

_memory_sf_cache: Optional[Dict[str, str]] = None


async def get_storefront_settings(db: AsyncSession) -> Dict[str, str]:
    """
    Fetches all customizable storefront settings from database.
    Falls back to cached values or defaults.
    """
    global _memory_sf_cache
    if _memory_sf_cache is not None:
        return _memory_sf_cache

    cached = await cache_get(CACHE_KEY_STOREFRONT)
    if cached and isinstance(cached, dict):
        _memory_sf_cache = cached
        return cached

    result: Dict[str, str] = dict(DEFAULT_STOREFRONT_CONFIG)

    try:
        keys_to_fetch = list(DEFAULT_STOREFRONT_CONFIG.keys())
        q = await db.execute(
            select(AppSetting).where(AppSetting.key.in_(keys_to_fetch))
        )
        rows = q.scalars().all()
        for r in rows:
            if r.value is not None:
                result[r.key] = r.value
    except Exception as e:
        logger.warning(f"Could not load storefront settings from DB: {e}")

    _memory_sf_cache = result
    await cache_set(CACHE_KEY_STOREFRONT, result, expire=600)
    return result


async def update_storefront_settings(
    db: AsyncSession, data: Dict[str, Any]
) -> Dict[str, str]:
    """
    Updates customizable storefront settings in the database.
    Clears cache immediately.
    """
    global _memory_sf_cache
    for key, val in data.items():
        if key in DEFAULT_STOREFRONT_CONFIG:
            clean_val = str(val).strip() if val is not None else ""
            res = await db.execute(select(AppSetting).where(AppSetting.key == key))
            item = res.scalar_one_or_none()
            if not item:
                item = AppSetting(
                    key=key,
                    value=clean_val,
                    description="Storefront Customization Setting",
                )
                db.add(item)
            else:
                item.value = clean_val

    await db.commit()
    _memory_sf_cache = None
    await cache_delete(CACHE_KEY_STOREFRONT)

    # Sync runtime settings attributes for immediate effect across services
    if "storefront_domain" in data:
        settings.STOREFRONT_DOMAIN = str(data["storefront_domain"]).strip()
    if "storefront_url" in data:
        settings.STOREFRONT_URL = str(data["storefront_url"]).strip()
    if "store_name" in data:
        settings.STORE_NAME = str(data["store_name"]).strip()
    if "store_description" in data:
        settings.STORE_DESCRIPTION = str(data["store_description"]).strip()
    if "store_phone" in data:
        settings.STORE_PHONE = str(data["store_phone"]).strip()
    if "store_address" in data:
        settings.STORE_ADDRESS = str(data["store_address"]).strip()

    return await get_storefront_settings(db)


async def get_storefront_setting(
    db: AsyncSession, key: str, default: Any = None
) -> Any:
    """Convenience helper to fetch a single storefront setting value"""
    cfg = await get_storefront_settings(db)
    return cfg.get(key, default)
