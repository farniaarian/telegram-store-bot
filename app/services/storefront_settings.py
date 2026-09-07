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
    "store_name": settings.STORE_NAME or "Global Commerce Store",
    "store_slogan": "Premium Quality Products with Fast Worldwide Shipping",
    "store_description": settings.STORE_DESCRIPTION or "Your premier destination for curated goods with guaranteed authenticity, secure payments, and worldwide delivery.",
    "store_keywords": "online shopping, international store, fast shipping, secure checkout, premium goods",
    "store_phone": settings.STORE_PHONE or "+1 (800) 555-0199",
    "store_address": settings.STORE_ADDRESS or "100 Broadway, New York, NY 10005, USA",
    "store_hours": "Monday - Friday: 9 AM - 8 PM EST • Saturday: 10 AM - 6 PM EST",
    "telegram_channel": "@global_store_updates",
    "telegram_support": "@global_store_support",
    "instagram_id": "globalstore_official",
    "storefront_domain": settings.STOREFRONT_DOMAIN or "",
    "storefront_url": settings.STOREFRONT_URL or "",

    # Currency
    "currency": "USD",
    "currency_symbol": "$",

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
    "footer_about_text": "Global Commerce Store is a premier online retailer delivering excellence to customers across North America, Europe, and internationally.",
    "footer_copyright": "© 2026 Global Commerce Store. All rights reserved.",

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
    return await get_storefront_settings(db)
