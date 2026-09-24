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
    "store_name": getattr(settings, "STORE_NAME", "My Online Store") or "My Online Store",
    "store_slogan": getattr(settings, "STORE_SLOGAN", "Quality Products with Fast Delivery"),
    "store_description": getattr(settings, "STORE_DESCRIPTION", "Your premier destination for curated goods with guaranteed authenticity and fast delivery."),
    "store_keywords": getattr(settings, "STORE_KEYWORDS", "online store, fast shipping, secure checkout, premium products"),
    "store_phone": getattr(settings, "STORE_PHONE", "+1 (800) 555-0199"),
    "store_address": getattr(settings, "STORE_ADDRESS", "100 Broadway, New York, NY 10005, USA"),
    "store_hours": getattr(settings, "STORE_HOURS", "Monday - Friday: 9 AM - 8 PM EST"),
    "store_logo_url": getattr(settings, "STORE_LOGO_URL", ""),
    "store_favicon_url": getattr(settings, "STORE_FAVICON_URL", ""),
    "brand_logo_icon": getattr(settings, "STORE_BRAND_ICON", "🛍️"),
    "store_theme_color": getattr(settings, "STORE_THEME_COLOR", "#3b82f6"),
    "telegram_channel": getattr(settings, "TELEGRAM_CHANNEL", "@store_updates"),
    "telegram_support": getattr(settings, "TELEGRAM_SUPPORT", "@store_support"),
    "instagram_id": getattr(settings, "INSTAGRAM_ID", ""),
    "storefront_domain": getattr(settings, "STOREFRONT_DOMAIN", "") or "",
    "storefront_url": getattr(settings, "STOREFRONT_URL", "") or "",

    # Currency
    "currency": getattr(settings, "STORE_CURRENCY", "USD"),
    "currency_symbol": getattr(settings, "STORE_CURRENCY_SYMBOL", "$"),

    # Telegram Bot
    "bot_welcome_message": getattr(settings, "BOT_WELCOME_MESSAGE", ""),

    # Hero Banner
    "hero_badge": "✨ Special Launch Offer — Worldwide Shipping",
    "hero_title": "Discover Exceptional Quality & Design",
    "hero_subtitle": "Explore our handpicked collection with express delivery across the United States, Europe, and worldwide.",
    "hero_cta_primary_text": "🛍 Shop Catalog",
    "hero_cta_primary_link": "/products",
    "hero_cta_secondary_text": "📦 Track Order",
    "hero_cta_secondary_link": "/order-track",
    "hero_image_url": "",

    # Top Announcement Bar
    "announcement_enabled": "true",
    "announcement_text": "🎉 Free express shipping on all orders over $50! Use code WELCOME10 for 10% off your first order.",
    "announcement_link": "",

    # Value Props / Features
    "feature_1_title": "100% Authentic Products",
    "feature_1_desc": "Sourced directly from verified manufacturers with guaranteed quality.",
    "feature_2_title": "Fast Worldwide Delivery",
    "feature_2_desc": "Express courier and postal shipping with end-to-end real-time tracking.",
    "feature_3_title": "24/7 Customer Support",
    "feature_3_desc": "Dedicated assistance via live Telegram chat and email around the clock.",
    "feature_4_title": "Secure Payments",
    "feature_4_desc": "Encrypted checkout supporting Stripe, Visa, MasterCard, PayPal, and Crypto.",

    # Footer
    "footer_about_text": "Delivering excellence to customers across North America, Europe, and internationally with guaranteed quality and secure payment.",
    "footer_copyright": "© 2026 All rights reserved.",

    # Trust Badges & Guarantees
    "trust_badges_enabled": "true",
    "trust_badges_title": "Security & Payment Guarantees",
    "enamad_code": "",
    "samandehi_code": "",
    "custom_trust_html": "",
    "trust_security_text": "Encrypted 256-Bit SSL Checkout with Stripe & PayPal Buyer Protection"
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


async def get_storefront_setting(db: AsyncSession, key: str, default: Any = "") -> str:
    """Convenience helper to get a single dynamic storefront setting"""
    cfg = await get_storefront_settings(db)
    return cfg.get(key, default)

