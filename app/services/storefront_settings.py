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
    # Brand & Identity
    "store_name": settings.STORE_NAME or "پت‌شاپ آنلاین مانلی",
    "store_slogan": "تضمین ۱۰۰٪ اصالت کالا و ارسال سریع به سراسر کشور",
    "store_description": settings.STORE_DESCRIPTION or "مرجع تخصصی خرید آنلاین غذا و ملزومات حیوانات خانگی با ضمانت اصالت کالا و ارسال سریع",
    "store_keywords": "پت شاپ, غذای سگ, غذای گربه, رویال کنین, رفلکس, خرید آنلاین غذای حیوانات, ملزومات پت",
    "store_phone": settings.STORE_PHONE or "021-12345678",
    "store_address": settings.STORE_ADDRESS or "تهران، سعادت‌آباد",
    "store_hours": "شنبه تا پنجشنبه ۹ الی ۲۱ • جمعه‌ها ۱۰ الی ۱۶",
    "telegram_channel": "@maneli_pet",
    "telegram_support": "@maneli_support",
    "instagram_id": "maneli.petshop",
    "storefront_domain": settings.STOREFRONT_DOMAIN or "",
    "storefront_url": settings.STOREFRONT_URL or "",

    # Hero Banner
    "hero_badge": "🐾 جشنواره تخفیف‌های شگفت‌انگیز فصل",
    "hero_title": "بهترین انتخاب‌ها برای پت دلبند شما",
    "hero_subtitle": "تنوع بی‌نظیر انواع غذای خشک، کنسرو، پوچ، ویتامین و تشویقی با ضمانت ۱۰۰٪ اصالت برندهای معتبر فرانسوی و آلمانی",
    "hero_cta_primary_text": "🛍 مشاهده محصولات و خرید",
    "hero_cta_primary_link": "/products",
    "hero_cta_secondary_text": "📦 پیگیری آنلاین سفارش",
    "hero_cta_secondary_link": "/order-track",
    "hero_image_url": "",

    # Top Announcement Bar
    "announcement_enabled": "true",
    "announcement_text": "🐾 تضمین ۱۰۰٪ اصالت کالا و تاریخ مصرف معتبر • ارسال فوری با بسته‌بندی ایمن به سراسر کشور",
    "announcement_link": "",

    # Value Props / Features
    "feature_1_title": "ضمانت ۱۰۰٪ اصالت کالا",
    "feature_1_desc": "واردات مستقیم معتبرترین برندهای اروپایی با هولوگرام",
    "feature_2_title": "ارسال سریع و مطمئن",
    "feature_2_desc": "تحویل روزانه در تهران و پست پیشتاز به تمام شهرهای ایران",
    "feature_3_title": "پشتیبانی تخصصی",
    "feature_3_desc": "مشاوره تغذیه و سلامت پت توسط کارشناسان در تلگرام و تلفن",
    "feature_4_title": "تضمین بهترین قیمت",
    "feature_4_desc": "قیمت‌گذاری منصفانه با نرخ روز و تخفیف‌های ویژه همراهان",

    # Footer
    "footer_about_text": "پت‌شاپ آنلاین مانلی مرجع تخصصی عرضه غذای خشک و مرطوب، تشویقی، مکمل‌های تقویتی و لوازم نگهداری سگ و گربه در ایران است. کلیه محصولات با تضمین سلامت فیزیکی و اصالت کالا عرضه می‌شوند.",
    "footer_copyright": "تمامی حقوق مادی و معنوی برای این فروشگاه محفوظ است.",

    # Trust Badges & Enamad
    "trust_badges_enabled": "true",
    "trust_badges_title": "نماد اعتماد و مجوزها",
    "enamad_code": "",
    "samandehi_code": "",
    "custom_trust_html": "",
    "trust_security_text": "خرید مطمئن با پروتکل امنیتی SSL و درگاه‌های معتبر بانکی"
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
        q = await db.execute(select(AppSetting).where(AppSetting.key.in_(keys_to_fetch)))
        rows = q.scalars().all()
        for r in rows:
            if r.value is not None:
                result[r.key] = r.value
    except Exception as e:
        logger.warning(f"Could not load storefront settings from DB: {e}")

    _memory_sf_cache = result
    await cache_set(CACHE_KEY_STOREFRONT, result, expire=600)
    return result


async def update_storefront_settings(db: AsyncSession, data: Dict[str, Any]) -> Dict[str, str]:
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
                item = AppSetting(key=key, value=clean_val, description="Storefront Customization Setting")
                db.add(item)
            else:
                item.value = clean_val

    await db.commit()
    _memory_sf_cache = None
    await cache_delete(CACHE_KEY_STOREFRONT)
    return await get_storefront_settings(db)
