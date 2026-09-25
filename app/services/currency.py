import logging
from typing import Optional, Tuple, Dict, Any
import httpx
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.setting import AppSetting
from app.models.product import Product

logger = logging.getLogger("store_bot.currency")

# Default FX rate: 1 USD = 0.92 EUR (or 1 EUR = ~1.087 USD)
DEFAULT_EUR_USD_RATE = 0.92

async def get_setting_value(session: AsyncSession, key: str, default: str) -> str:
    """Helper to get a setting value from DB or fallback to default"""
    result = await session.execute(select(AppSetting).where(AppSetting.key == key))
    setting = result.scalar_one_or_none()
    return setting.value if setting else default

async def set_setting_value(session: AsyncSession, key: str, value: str, description: Optional[str] = None):
    """Helper to set a setting value in DB"""
    result = await session.execute(select(AppSetting).where(AppSetting.key == key))
    setting = result.scalar_one_or_none()
    if setting:
        setting.value = str(value)
        if description:
            setting.description = description
    else:
        setting = AppSetting(key=key, value=str(value), description=description)
        session.add(setting)
    await session.commit()

async def fetch_live_fx_rate(base: str = "USD", target: str = "EUR") -> float:
    """
    Fetch live international foreign exchange rate (e.g. USD to EUR).
    Falls back to configured default rate if offline.
    """
    headers = {
        "User-Agent": "Mozilla/5.0 (GlobalStoreBot/2.0)",
        "Accept": "application/json"
    }
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(f"https://open.er-api.com/v6/latest/{base.upper()}", headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                rates = data.get("rates", {})
                if target.upper() in rates:
                    rate = float(rates[target.upper()])
                    logger.info(f"Live FX rate fetched: 1 {base} = {rate} {target}")
                    return rate
    except Exception as e:
        logger.debug(f"Live FX rate check failed ({e}), using default fallback rate.")

    return DEFAULT_EUR_USD_RATE

async def fetch_live_usd_rate(custom_url: Optional[str] = None) -> Optional[float]:
    """Compatibility helper - returns 1.0 for USD baseline"""
    return 1.0

async def fetch_live_eur_rate() -> Optional[float]:
    """Fetch live EUR rate relative to USD"""
    return await fetch_live_fx_rate("USD", "EUR")

async def get_eur_rate(session: AsyncSession) -> float:
    """Retrieve EUR rate from DB settings or fallback"""
    eur_str = await get_setting_value(session, "eur_fx_rate", "")
    if eur_str:
        try:
            return float(eur_str)
        except ValueError:
            pass
    return DEFAULT_EUR_USD_RATE

def compute_selling_price(
    base_cost_usd: float,
    margin_percent: float = 15.0,
    fixed_fee: float = 0.0,
    margin_mode: str = "MARKUP"
) -> float:
    """
    Calculate retail price in USD directly with margin and fixed fee.
    - MARKUP: (base_cost_usd * (1 + margin / 100)) + fixed_fee
    - MARGIN: (base_cost_usd / (1 - margin / 100)) + fixed_fee
    """
    if not base_cost_usd or base_cost_usd <= 0:
        return 0.0

    if margin_mode == "MARGIN":
        safe_margin = min(max(margin_percent, 0.0), 95.0)
        with_margin = base_cost_usd / (1.0 - (safe_margin / 100.0))
    else:
        with_margin = base_cost_usd * (1.0 + (margin_percent / 100.0))

    total = with_margin + fixed_fee
    return round(max(total, 0.0), 2)

def compute_toman_price(
    usd_price: float,
    dollar_rate: float = 1.0,
    margin_percent: float = 15.0,
    fixed_fee: float = 0.0,
    rounding_unit: int = 0,
    margin_mode: str = "MARKUP"
) -> int:
    """
    Direct price calculation helper.
    Returns retail price as integer cents or direct units.
    """
    if dollar_rate and dollar_rate > 100:
        base_cost = usd_price * dollar_rate
        if margin_mode == "MARGIN":
            safe_margin = min(max(margin_percent, 0.0), 95.0)
            with_margin = base_cost / (1.0 - (safe_margin / 100.0))
        else:
            with_margin = base_cost * (1.0 + (margin_percent / 100.0))
        total = with_margin + fixed_fee
        if rounding_unit > 0:
            total = round(total / rounding_unit) * rounding_unit
        return int(round(total))

    price_val = compute_selling_price(usd_price, margin_percent, fixed_fee, margin_mode)
    # Return as cents for integer column compatibility (e.g. $24.99 -> 2499)
    return int(round(price_val * 100))

def get_pricing_breakdown(
    usd_price: float,
    dollar_rate: float = 1.0,
    margin_percent: float = 15.0,
    fixed_fee: float = 0.0,
    margin_mode: str = "MARKUP"
) -> dict:
    """Provides a detailed breakdown of retail price calculation in USD and EUR"""
    if dollar_rate and dollar_rate > 100:
        base_cost = usd_price * dollar_rate
        if margin_mode == "MARGIN":
            safe_margin = min(max(margin_percent, 0.0), 95.0)
            with_margin = base_cost / (1.0 - (safe_margin / 100.0))
        else:
            with_margin = base_cost * (1.0 + (margin_percent / 100.0))
        final = with_margin + fixed_fee
        profit = max(round(final - base_cost - fixed_fee), 0)
        return {
            "usd_price": usd_price,
            "dollar_rate": dollar_rate,
            "base_usd": usd_price,
            "margin_percent": margin_percent,
            "profit_usd": max(round(final / dollar_rate - usd_price), 0),
            "fixed_fee": fixed_fee,
            "final_usd": round(final / dollar_rate, 2),
            "final_eur": round((final / dollar_rate) * DEFAULT_EUR_USD_RATE, 2),
            "base_toman": int(base_cost),
            "profit_toman": int(profit),
            "final_toman": int(final),
            "margin_mode": margin_mode
        }

    final_usd = compute_selling_price(usd_price, margin_percent, fixed_fee, margin_mode)
    profit_usd = max(round(final_usd - usd_price - fixed_fee, 2), 0.0)
    final_eur = round(final_usd * DEFAULT_EUR_USD_RATE, 2)
    return {
        "usd_price": usd_price,
        "dollar_rate": 1.0,
        "base_usd": usd_price,
        "margin_percent": margin_percent,
        "profit_usd": profit_usd,
        "fixed_fee": fixed_fee,
        "final_usd": final_usd,
        "final_eur": final_eur,
        "base_toman": usd_price,
        "profit_toman": profit_usd,
        "final_toman": final_usd,
        "margin_mode": margin_mode
    }

async def get_extended_pricing_config(session: AsyncSession) -> dict:
    """
    Retrieve full pricing configuration for global/generic storefront:
    - usd_rate, aed_rate, base_currency ('USD' or 'AED'), effective_rate
    - auto_update_enabled (bool), rate_change_threshold (float)
    - margin_percent, fixed_fee, margin_mode, margin_scope, custom_api_url
    """
    usd_rate_str = await get_setting_value(session, "usd_rate", str(getattr(settings, "DEFAULT_USD_RATE", 1.0)))
    aed_rate_str = await get_setting_value(session, "aed_rate", str(getattr(settings, "DEFAULT_AED_RATE", 3.67)))
    margin_str = await get_setting_value(session, "margin_percent", str(getattr(settings, "DEFAULT_MARGIN_PERCENT", 15.0)))
    fee_str = await get_setting_value(session, "fixed_fee", str(getattr(settings, "DEFAULT_FIXED_FEE", 0.0)))
    base_curr_str = await get_setting_value(session, "pricing_base_currency", getattr(settings, "DEFAULT_PRICING_BASE_CURRENCY", "USD"))
    auto_update_str = await get_setting_value(session, "auto_update_prices", "false")
    threshold_str = await get_setting_value(session, "rate_change_threshold", "1.0")
    margin_mode = await get_setting_value(session, "margin_mode", "MARKUP")
    margin_scope = await get_setting_value(session, "margin_scope", "PER_PRODUCT")
    custom_api_url = await get_setting_value(session, "custom_usd_api_url", "")

    try:
        usd_rate = float(usd_rate_str)
    except ValueError:
        usd_rate = 1.0

    try:
        aed_rate = float(aed_rate_str)
    except ValueError:
        aed_rate = 3.67

    try:
        margin_percent = float(margin_str)
    except ValueError:
        margin_percent = 15.0

    try:
        fixed_fee = float(fee_str)
    except ValueError:
        fixed_fee = 0.0

    try:
        threshold = float(threshold_str)
    except ValueError:
        threshold = 1.0

    base_currency = base_curr_str.upper() if base_curr_str and base_curr_str.upper() in ("USD", "AED") else "USD"
    auto_update_enabled = str(auto_update_str).lower() in ("true", "1", "yes", "on")
    effective_rate = aed_rate if base_currency == "AED" else usd_rate

    return {
        "usd_rate": usd_rate,
        "aed_rate": aed_rate,
        "base_currency": base_currency,
        "effective_rate": effective_rate,
        "auto_update_enabled": auto_update_enabled,
        "rate_change_threshold": threshold,
        "margin_percent": margin_percent,
        "fixed_fee": fixed_fee,
        "margin_mode": margin_mode,
        "margin_scope": margin_scope,
        "custom_api_url": custom_api_url,
    }

async def get_pricing_config(session: AsyncSession) -> Tuple[float, float, float]:
    """Retrieve active pricing configuration (baseline_rate, margin_percent, fixed_fee)"""
    margin_str = await get_setting_value(session, "margin_percent", "15.0")
    fee_str = await get_setting_value(session, "fixed_fee", "0.0")

    try:
        margin_percent = float(margin_str)
    except ValueError:
        margin_percent = 15.0

    try:
        fixed_fee = float(fee_str)
    except ValueError:
        fixed_fee = 0.0

    return 1.0, margin_percent, fixed_fee

def format_currency_amount(amount: float, currency: str = "USD") -> str:
    """Format any monetary amount in USD ($) or EUR (€)"""
    curr = (currency or "USD").upper()
    if curr == "EUR":
        return f"€{float(amount):,.2f}"
    else:  # USD is default
        return f"${float(amount):,.2f}"

def convert_product_price(product: Product, currency: str = "USD", usd_rate: float = 1.0, eur_rate: float = DEFAULT_EUR_USD_RATE) -> Tuple[float, str]:
    """
    Returns (raw_amount: float, formatted_display: str) for a product in USD or EUR.
    """
    curr = (currency or "USD").upper()

    # Base price in USD
    usd_val = float(product.base_price_usd or 0.0)
    if usd_val <= 0 and product.current_price_irr:
        # Fallback if stored as cents
        usd_val = round(float(product.current_price_irr) / 100.0, 2)

    if curr == "EUR":
        eur_val = round(usd_val * (eur_rate or DEFAULT_EUR_USD_RATE), 2)
        return eur_val, f"€{eur_val:,.2f}"
    else:
        return usd_val, f"${usd_val:,.2f}"

async def update_all_product_prices(session: AsyncSession, new_rate: Optional[float] = None) -> int:
    """Recalculate retail prices for all products in USD"""
    _, margin_percent, fixed_fee = await get_pricing_config(session)
    margin_mode = await get_setting_value(session, "margin_mode", "MARKUP")

    result = await session.execute(
        select(Product).where((Product.base_price_usd.isnot(None)) | (Product.wholesale_price_usd.isnot(None)))
    )
    products = result.scalars().all()
    updated_count = 0

    for prod in products:
        if prod.fixed_price_irr and prod.fixed_price_irr > 0:
            if prod.current_price_irr != prod.fixed_price_irr:
                prod.current_price_irr = prod.fixed_price_irr
                updated_count += 1
        elif prod.base_price_usd and prod.base_price_usd > 0:
            final_usd = compute_selling_price(prod.base_price_usd, margin_percent, fixed_fee, margin_mode)
            prod.current_price_irr = int(round(final_usd * 100))
            updated_count += 1

    await session.commit()
    logger.info(f"Updated USD prices for {updated_count} products.")
    return updated_count
