import logging
from typing import Optional, Tuple
import httpx
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.setting import AppSetting
from app.models.product import Product

logger = logging.getLogger("store_bot.currency")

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

async def fetch_live_usd_rate() -> Optional[float]:
    """
    Fetch live USD/Tether price in Tomans.
    Primary source: Nobitex Public API (USDT/IRT is 1:1 with free market Dollar).
    Returns rate in Tomans (e.g. 93500.0).
    """
    headers = {
        "User-Agent": "Mozilla/5.0 (StoreBot/1.0)",
        "Accept": "application/json"
    }

    # 1. Nobitex orderbook / lastTradePrice
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get("https://api.nobitex.ir/v2/orderbook/USDTIRT", headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                if data.get("status") == "ok" and "lastTradePrice" in data:
                    rate = float(data["lastTradePrice"])
                    if rate > 10000:
                        logger.info(f"Fetched live USD rate from Nobitex: {rate:,.0f} Toman")
                        return rate
    except Exception as e:
        logger.warning(f"Nobitex API check failed: {e}")

    # 2. Secondary source: Nobitex market stats
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get("https://api.nobitex.ir/market/stats", headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                stats = data.get("stats", {})
                usdt_stat = stats.get("usdt-rls") or stats.get("usdt-irt")
                if usdt_stat and "latest" in usdt_stat:
                    raw_val = float(usdt_stat["latest"])
                    # If returned in Rials, convert to Tomans
                    if raw_val > 500000:
                        return raw_val / 10.0
                    elif raw_val > 10000:
                        return raw_val
    except Exception as e:
        logger.warning(f"Nobitex secondary stats failed: {e}")

    logger.warning("Could not fetch live rate from APIs; using configured default or DB rate.")
    return None

def compute_toman_price(
    usd_price: float,
    dollar_rate: float,
    margin_percent: float = 15.0,
    fixed_fee: float = 0.0,
    rounding_unit: int = 1000
) -> int:
    """
    Calculate Toman product price based on USD base price and formula.
    Formula: ((usd_price * dollar_rate) * (1 + margin / 100)) + fixed_fee
    Result rounded to nearest `rounding_unit` (e.g. 1,000 Tomans).
    """
    if not usd_price or usd_price <= 0:
        return 0

    base_toman = usd_price * dollar_rate
    with_margin = base_toman * (1.0 + (margin_percent / 100.0))
    total_raw = with_margin + fixed_fee

    if rounding_unit > 0:
        rounded = round(total_raw / rounding_unit) * rounding_unit
    else:
        rounded = round(total_raw)

    return int(max(rounded, 0))

async def get_pricing_config(session: AsyncSession) -> Tuple[float, float, float]:
    """Retrieve active dollar_rate, margin_percent, and fixed_fee"""
    usd_rate_str = await get_setting_value(session, "usd_rate", str(settings.DEFAULT_USD_RATE))
    margin_str = await get_setting_value(session, "margin_percent", str(settings.DEFAULT_MARGIN_PERCENT))
    fee_str = await get_setting_value(session, "fixed_fee", str(settings.DEFAULT_FIXED_FEE))

    try:
        usd_rate = float(usd_rate_str)
    except ValueError:
        usd_rate = settings.DEFAULT_USD_RATE

    try:
        margin_percent = float(margin_str)
    except ValueError:
        margin_percent = settings.DEFAULT_MARGIN_PERCENT

    try:
        fixed_fee = float(fee_str)
    except ValueError:
        fixed_fee = settings.DEFAULT_FIXED_FEE

    return usd_rate, margin_percent, fixed_fee

async def update_all_product_prices(session: AsyncSession, new_rate: Optional[float] = None) -> int:
    """
    Recalculate prices for all products that have base_price_usd.
    If new_rate is provided, saves it in settings.
    Returns number of updated products.
    """
    if new_rate is not None and new_rate > 0:
        await set_setting_value(session, "usd_rate", str(new_rate), "Current USD to Toman exchange rate")
        usd_rate = new_rate
        _, margin_percent, fixed_fee = await get_pricing_config(session)
    else:
        usd_rate, margin_percent, fixed_fee = await get_pricing_config(session)

    # Fetch products with USD base price
    result = await session.execute(select(Product).where(Product.base_price_usd.isnot(None)))
    products = result.scalars().all()

    updated_count = 0
    for prod in products:
        if prod.base_price_usd and prod.base_price_usd > 0:
            computed = compute_toman_price(
                usd_price=prod.base_price_usd,
                dollar_rate=usd_rate,
                margin_percent=margin_percent,
                fixed_fee=fixed_fee
            )
            if prod.current_price_irr != computed:
                prod.current_price_irr = computed
                updated_count += 1

    await session.commit()
    logger.info(f"Updated prices for {updated_count} products using USD rate {usd_rate:,.0f} Toman.")
    return updated_count

async def fetch_live_eur_rate() -> Optional[float]:
    """
    Fetch live EUR price in Tomans.
    Primary source: Nobitex EURIRT or EUR/USD calculation.
    """
    headers = {"User-Agent": "Mozilla/5.0 (StoreBot/1.0)", "Accept": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get("https://api.nobitex.ir/v2/orderbook/EURIRT", headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                if data.get("status") == "ok" and "lastTradePrice" in data:
                    rate = float(data["lastTradePrice"])
                    if rate > 10000:
                        return rate
    except Exception as e:
        logger.debug(f"Nobitex EURIRT check failed: {e}")
    return None

async def get_eur_rate(session: AsyncSession) -> float:
    """Retrieve EUR rate in Tomans from DB settings or fallback to USD * 1.08"""
    usd_rate, _, _ = await get_pricing_config(session)
    eur_str = await get_setting_value(session, "eur_rate", "")
    if eur_str:
        try:
            return float(eur_str)
        except ValueError:
            pass
    # Fallback to 1.08x USD
    return round(usd_rate * 1.08)

def convert_product_price(product: Product, currency: str, usd_rate: float, eur_rate: float) -> Tuple[float, str]:
    """
    Returns (raw_amount: float, formatted_display: str) for a product in the requested currency:
    - 'IRT': e.g. (1500000.0, '۱,۵۰۰,۰۰۰ تومان')
    - 'USD': e.g. (16.20, '$16.20')
    - 'EUR': e.g. (15.00, '€15.00')
    """
    curr = (currency or "IRT").upper()
    if curr == "USD":
        if product.base_price_usd and product.base_price_usd > 0:
            val = round(product.base_price_usd, 2)
        else:
            val = round(product.current_price_irr / (usd_rate or 1.0), 2)
        return val, f"${val:,.2f}"

    elif curr == "EUR":
        if product.base_price_usd and product.base_price_usd > 0:
            eur_usd_ratio = eur_rate / usd_rate if (usd_rate > 0 and eur_rate > 0) else 1.08
            val = round(product.base_price_usd / eur_usd_ratio, 2)
        else:
            val = round(product.current_price_irr / (eur_rate or 1.0), 2)
        return val, f"€{val:,.2f}"

    else: # IRT (تومان)
        val = float(product.current_price_irr)
        return val, f"{product.current_price_irr:,.0f} تومان"

def format_currency_amount(amount: float, currency: str) -> str:
    """Format any monetary amount in the specified currency"""
    curr = (currency or "IRT").upper()
    if curr == "USD":
        return f"${amount:,.2f}"
    elif curr == "EUR":
        return f"€{amount:,.2f}"
    else:
        return f"{amount:,.0f} تومان"
