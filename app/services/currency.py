import logging
from typing import Optional, Tuple
import httpx
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.setting import AppSetting
from app.models.product import Product

logger = logging.getLogger("store_bot.currency")

# Official UAE Dirham (AED) to US Dollar (USD) pegged exchange rate (1 USD = 3.6725 AED)
AED_PEG_RATE = 3.6725


async def get_setting_value(session: AsyncSession, key: str, default: str) -> str:
    """Helper to get a setting value from DB or fallback to default"""
    result = await session.execute(select(AppSetting).where(AppSetting.key == key))
    setting = result.scalar_one_or_none()
    return setting.value if setting else default


async def set_setting_value(
    session: AsyncSession, key: str, value: str, description: Optional[str] = None
):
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


async def fetch_live_usd_rate(custom_url: Optional[str] = None) -> Optional[float]:
    """
    Fetch live USD/Tether price in Tomans.
    Supports:
    1. Custom API endpoint if configured
    2. Nobitex Public API (orderbook & stats)
    3. Wallex Public API
    4. Ramzinex Public API
    Returns rate in Tomans.
    """
    headers = {"User-Agent": "Mozilla/5.0 (StoreBot/1.0)", "Accept": "application/json"}

    # 0. Custom API endpoint if provided
    if custom_url:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(custom_url, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    # Try common price keys: price, rate, usdt, usd, latest
                    for k in ["price", "rate", "usdt", "usd", "latest", "value"]:
                        if k in data and isinstance(data[k], (int, float, str)):
                            try:
                                v = float(data[k])
                                rate = v / 10.0 if v > 500000 else v
                                if rate > 10000:
                                    logger.info(
                                        f"Fetched live USD rate from custom API: {rate:,.0f} Toman"
                                    )
                                    return rate
                            except ValueError:
                                pass
        except Exception as e:
            logger.warning(f"Custom USD API fetch failed: {e}")

    # 1. Nobitex orderbook / lastTradePrice
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://api.nobitex.ir/v2/orderbook/USDTIRT", headers=headers
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get("status") == "ok" and "lastTradePrice" in data:
                    rate = float(data["lastTradePrice"])
                    if rate > 10000:
                        logger.info(
                            f"Fetched live USD rate from Nobitex: {rate:,.0f} Toman"
                        )
                        return rate
    except Exception as e:
        logger.warning(f"Nobitex orderbook API check failed: {e}")

    # 2. Nobitex market stats
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://api.nobitex.ir/market/stats", headers=headers
            )
            if resp.status_code == 200:
                data = resp.json()
                stats = data.get("stats", {})
                usdt_stat = stats.get("usdt-rls") or stats.get("usdt-irt")
                if usdt_stat and "latest" in usdt_stat:
                    raw_val = float(usdt_stat["latest"])
                    rate = raw_val / 10.0 if raw_val > 500000 else raw_val
                    if rate > 10000:
                        return rate
    except Exception as e:
        logger.warning(f"Nobitex stats API failed: {e}")

    # 3. Wallex Public API
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://api.wallex.ir/v1/currencies/stats", headers=headers
            )
            if resp.status_code == 200:
                data = resp.json()
                stats = data.get("result", {}).get("currencies", {})
                usdt = stats.get("USDTTMN") or stats.get("USDT")
                if usdt and "latest_price" in usdt:
                    rate = float(usdt["latest_price"])
                    if rate > 10000:
                        logger.info(
                            f"Fetched live USD rate from Wallex: {rate:,.0f} Toman"
                        )
                        return rate
    except Exception as e:
        logger.warning(f"Wallex API failed: {e}")

    # 4. Ramzinex Public API
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://publicapi.ramzinex.com/exchange/api/v1.0/exchange/pairs/11/ticker",
                headers=headers,
            )
            if resp.status_code == 200:
                data = resp.json()
                price_rial = data.get("data", {}).get("buy")
                if price_rial and float(price_rial) > 100000:
                    rate = float(price_rial) / 10.0  # Rial to Toman
                    logger.info(
                        f"Fetched live USD rate from Ramzinex: {rate:,.0f} Toman"
                    )
                    return rate
    except Exception as e:
        logger.warning(f"Ramzinex API failed: {e}")

    # 5. Tetherland Public API
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://api.tetherland.com/currencies", headers=headers
            )
            if resp.status_code == 200:
                data = resp.json()
                tether_price = (
                    data.get("data", {})
                    .get("currencies", {})
                    .get("USDT", {})
                    .get("price")
                )
                if tether_price and float(tether_price) > 10000:
                    rate = float(tether_price)
                    logger.info(
                        f"Fetched live USD rate from Tetherland: {rate:,.0f} Toman"
                    )
                    return rate
    except Exception as e:
        logger.warning(f"Tetherland API failed: {e}")

    logger.warning(
        "Could not fetch live rate from external APIs; using configured database rate."
    )
    return None


async def fetch_live_aed_rate(
    custom_url: Optional[str] = None, usd_rate: Optional[float] = None
) -> Optional[float]:
    """
    Fetch live UAE Dirham (AED) price in Tomans.
    Supports:
    1. Custom API endpoint if configured
    2. Pegged conversion from live USD rate (1 USD = 3.6725 AED)
    Returns rate in Tomans.
    """
    headers = {"User-Agent": "Mozilla/5.0 (StoreBot/1.0)", "Accept": "application/json"}

    # 1. Custom API if provided
    if custom_url:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(custom_url, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    for k in ["aed", "dirham", "price", "rate", "latest", "value"]:
                        if k in data and isinstance(data[k], (int, float, str)):
                            try:
                                v = float(data[k])
                                rate = v / 10.0 if v > 100000 else v
                                if rate > 3000:
                                    logger.info(
                                        f"Fetched live AED rate from custom API: {rate:,.0f} Toman"
                                    )
                                    return rate
                            except ValueError:
                                pass
        except Exception as e:
            logger.warning(f"Custom AED API fetch failed: {e}")

    # 2. Derive from USD rate (official UAE peg 1 USD = 3.6725 AED)
    effective_usd = usd_rate or await fetch_live_usd_rate(custom_url=custom_url)
    if effective_usd and effective_usd > 10000:
        aed = round(effective_usd / AED_PEG_RATE, 1)
        logger.info(
            f"Derived live AED rate from USD ({effective_usd:,.0f} Toman): {aed:,.0f} Toman"
        )
        return aed

    return None


async def fetch_live_rate_by_currency(
    currency_code: str = "USD", custom_url: Optional[str] = None
) -> Optional[float]:
    """Fetch live exchange rate based on target currency ('USD' or 'AED')"""
    curr = (currency_code or "USD").upper()
    if curr == "AED":
        return await fetch_live_aed_rate(custom_url=custom_url)
    return await fetch_live_usd_rate(custom_url=custom_url)


def compute_toman_price(
    usd_price: float,
    dollar_rate: float,
    margin_percent: float = 15.0,
    fixed_fee: float = 0.0,
    rounding_unit: int = 1000,
    margin_mode: str = "MARKUP",
) -> int:
    """
    Calculate Toman product price based on USD base price and formula.
    - MARKUP mode: ((usd_price * dollar_rate) * (1 + margin / 100)) + fixed_fee
    - MARGIN mode: ((usd_price * dollar_rate) / (1 - margin / 100)) + fixed_fee
    Result rounded to nearest `rounding_unit` (e.g. 1,000 Tomans).
    """
    if not usd_price or usd_price <= 0:
        return 0

    base_toman = usd_price * dollar_rate

    if margin_mode == "MARGIN":
        safe_margin = min(max(margin_percent, 0.0), 95.0)
        with_margin = base_toman / (1.0 - (safe_margin / 100.0))
    else:  # MARKUP
        with_margin = base_toman * (1.0 + (margin_percent / 100.0))

    total_raw = with_margin + fixed_fee

    if rounding_unit > 0:
        rounded = round(total_raw / rounding_unit) * rounding_unit
    else:
        rounded = round(total_raw)

    return int(max(rounded, 0))


def get_pricing_breakdown(
    usd_price: float,
    dollar_rate: float,
    margin_percent: float = 15.0,
    fixed_fee: float = 0.0,
    margin_mode: str = "MARKUP",
) -> dict:
    """Provides a detailed transparent breakdown of price calculation"""
    base_toman = int(usd_price * dollar_rate)
    final_price = compute_toman_price(
        usd_price, dollar_rate, margin_percent, fixed_fee, margin_mode=margin_mode
    )
    profit_toman = max(final_price - base_toman - int(fixed_fee), 0)
    return {
        "usd_price": usd_price,
        "dollar_rate": dollar_rate,
        "base_toman": base_toman,
        "margin_percent": margin_percent,
        "profit_toman": profit_toman,
        "fixed_fee": int(fixed_fee),
        "final_toman": final_price,
        "margin_mode": margin_mode,
    }


async def get_pricing_config(session: AsyncSession) -> Tuple[float, float, float]:
    """Retrieve active dollar_rate, margin_percent, and fixed_fee (backward compatible 3-tuple)"""
    conf = await get_extended_pricing_config(session)
    return conf["effective_rate"], conf["margin_percent"], conf["fixed_fee"]


async def get_extended_pricing_config(session: AsyncSession) -> dict:
    """
    Retrieve full pricing configuration:
    - usd_rate, aed_rate, base_currency ('USD' or 'AED'), effective_rate
    - auto_update_enabled (bool), rate_change_threshold (float)
    - margin_percent, fixed_fee, margin_mode, margin_scope, custom_api_url
    """
    usd_rate_str = await get_setting_value(
        session, "usd_rate", str(settings.DEFAULT_USD_RATE)
    )
    aed_rate_str = await get_setting_value(
        session, "aed_rate", str(settings.DEFAULT_AED_RATE)
    )
    margin_str = await get_setting_value(
        session, "margin_percent", str(settings.DEFAULT_MARGIN_PERCENT)
    )
    fee_str = await get_setting_value(
        session, "fixed_fee", str(settings.DEFAULT_FIXED_FEE)
    )
    base_curr_str = await get_setting_value(
        session, "pricing_base_currency", settings.DEFAULT_PRICING_BASE_CURRENCY
    )
    auto_update_str = await get_setting_value(
        session, "auto_update_prices", str(settings.DEFAULT_AUTO_UPDATE_PRICES).lower()
    )
    threshold_str = await get_setting_value(
        session, "rate_change_threshold", str(settings.DEFAULT_RATE_CHANGE_THRESHOLD)
    )
    margin_mode = await get_setting_value(session, "margin_mode", "MARKUP")
    margin_scope = await get_setting_value(session, "margin_scope", "PER_PRODUCT")
    custom_api_url = await get_setting_value(session, "custom_usd_api_url", "")

    try:
        usd_rate = float(usd_rate_str)
    except ValueError:
        usd_rate = settings.DEFAULT_USD_RATE

    try:
        aed_rate = float(aed_rate_str)
    except ValueError:
        aed_rate = settings.DEFAULT_AED_RATE

    try:
        margin_percent = float(margin_str)
    except ValueError:
        margin_percent = settings.DEFAULT_MARGIN_PERCENT

    try:
        fixed_fee = float(fee_str)
    except ValueError:
        fixed_fee = settings.DEFAULT_FIXED_FEE

    try:
        threshold = float(threshold_str)
    except ValueError:
        threshold = settings.DEFAULT_RATE_CHANGE_THRESHOLD

    base_currency = (
        base_curr_str.upper()
        if base_curr_str and base_curr_str.upper() in ("USD", "AED")
        else "USD"
    )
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


async def update_all_product_prices(
    session: AsyncSession,
    new_rate: Optional[float] = None,
    target_currency: Optional[str] = None,
    force: bool = False,
) -> int:
    """
    Recalculate prices for all products and variations that have base_price_usd.
    Respects:
    - Base currency (USD or AED)
    - Rate change threshold (in Tomans) unless force=True
    - Per-product custom margins and wholesale prices
    Returns number of updated products/variations (0 if skipped due to threshold or no changes).
    """
    conf = await get_extended_pricing_config(session)
    base_currency = (target_currency or conf["base_currency"]).upper()
    if base_currency not in ("USD", "AED"):
        base_currency = "USD"

    margin_percent = conf["margin_percent"]
    fixed_fee = conf["fixed_fee"]
    margin_mode = conf["margin_mode"]
    margin_scope = conf["margin_scope"]
    threshold = conf["rate_change_threshold"]

    current_applied_rate = (
        conf["aed_rate"] if base_currency == "AED" else conf["usd_rate"]
    )
    last_applied_key = f"last_repriced_{base_currency.lower()}_rate"
    last_applied_str = await get_setting_value(
        session, last_applied_key, str(current_applied_rate)
    )
    try:
        last_applied_rate = float(last_applied_str)
    except ValueError:
        last_applied_rate = current_applied_rate

    if new_rate is not None and new_rate > 0:
        # Check threshold
        if not force and threshold > 0 and last_applied_rate > 0:
            delta = abs(new_rate - last_applied_rate)
            if delta < threshold:
                logger.info(
                    f"Price update skipped: {base_currency} rate delta ({delta:,.1f} Toman) "
                    f"is below threshold ({threshold:,.1f} Toman). "
                    f"Last applied: {last_applied_rate:,.0f}, New: {new_rate:,.0f}."
                )
                return 0

        # Apply new rate
        if base_currency == "AED":
            await set_setting_value(
                session, "aed_rate", str(new_rate), "Current AED to Toman exchange rate"
            )
            await set_setting_value(
                session, last_applied_key, str(new_rate), "Last applied AED rate"
            )
            derived_usd = round(new_rate * AED_PEG_RATE)
            await set_setting_value(
                session, "usd_rate", str(derived_usd), "Derived USD rate from AED"
            )
            effective_rate = new_rate
        else:
            await set_setting_value(
                session, "usd_rate", str(new_rate), "Current USD to Toman exchange rate"
            )
            await set_setting_value(
                session, last_applied_key, str(new_rate), "Last applied USD rate"
            )
            derived_aed = round(new_rate / AED_PEG_RATE, 1)
            await set_setting_value(
                session, "aed_rate", str(derived_aed), "Derived AED rate from USD"
            )
            effective_rate = new_rate
    else:
        effective_rate = (
            conf["aed_rate"] if base_currency == "AED" else conf["usd_rate"]
        )

    # Fetch products with base price or wholesale price
    result = await session.execute(
        select(Product).where(
            (Product.base_price_usd.isnot(None))
            | (Product.wholesale_price_usd.isnot(None))
        )
    )
    products = result.scalars().all()

    updated_count = 0
    for prod in products:
        p_margin = (
            prod.custom_margin_percent
            if (
                margin_scope == "PER_PRODUCT" and prod.custom_margin_percent is not None
            )
            else margin_percent
        )
        p_fee = (
            float(prod.custom_fixed_fee)
            if (margin_scope == "PER_PRODUCT" and prod.custom_fixed_fee is not None)
            else fixed_fee
        )

        # Respect manually pinned fixed Toman price
        if prod.fixed_price_irr and prod.fixed_price_irr > 0:
            if prod.current_price_irr != prod.fixed_price_irr:
                prod.current_price_irr = prod.fixed_price_irr
                updated_count += 1
        elif prod.base_price_usd and prod.base_price_usd > 0:
            computed = compute_toman_price(
                usd_price=prod.base_price_usd,
                dollar_rate=effective_rate,
                margin_percent=p_margin,
                fixed_fee=p_fee,
                margin_mode=margin_mode,
            )
            if prod.current_price_irr != computed:
                prod.current_price_irr = computed
                updated_count += 1

        if prod.wholesale_price_irr and prod.wholesale_price_irr > 0:
            pass  # preserve manually fixed wholesale price
        elif prod.wholesale_price_usd and prod.wholesale_price_usd > 0:
            w_margin = min(p_margin, 5.0)
            computed_ws = compute_toman_price(
                usd_price=prod.wholesale_price_usd,
                dollar_rate=effective_rate,
                margin_percent=w_margin,
                fixed_fee=0,
                margin_mode=margin_mode,
            )
            prod.wholesale_price_irr = computed_ws

    # Fetch variations with base price or wholesale price
    from app.models.product import ProductVariation

    var_result = await session.execute(
        select(ProductVariation).where(
            (ProductVariation.base_price_usd.isnot(None))
            | (ProductVariation.wholesale_price_usd.isnot(None))
            | (ProductVariation.fixed_price_irr.isnot(None))
        )
    )
    variations = var_result.scalars().all()
    for var in variations:
        v_margin = (
            var.custom_margin_percent
            if (margin_scope == "PER_PRODUCT" and var.custom_margin_percent is not None)
            else margin_percent
        )
        v_fee = (
            float(var.custom_fixed_fee)
            if (margin_scope == "PER_PRODUCT" and var.custom_fixed_fee is not None)
            else fixed_fee
        )

        if var.fixed_price_irr and var.fixed_price_irr > 0:
            if var.current_price_irr != var.fixed_price_irr:
                var.current_price_irr = var.fixed_price_irr
                updated_count += 1
        elif var.base_price_usd and var.base_price_usd > 0:
            computed = compute_toman_price(
                usd_price=var.base_price_usd,
                dollar_rate=effective_rate,
                margin_percent=v_margin,
                fixed_fee=v_fee,
                margin_mode=margin_mode,
            )
            if var.current_price_irr != computed:
                var.current_price_irr = computed
                updated_count += 1

        if var.wholesale_price_usd and var.wholesale_price_usd > 0:
            w_margin = min(v_margin, 5.0)
            computed_ws = compute_toman_price(
                usd_price=var.wholesale_price_usd,
                dollar_rate=effective_rate,
                margin_percent=w_margin,
                fixed_fee=0,
                margin_mode=margin_mode,
            )
            var.wholesale_price_irr = computed_ws

    await session.commit()
    logger.info(
        f"Updated prices for {updated_count} products/variations using {base_currency} rate "
        f"{effective_rate:,.1f} Toman ({margin_mode} mode)."
    )

    # Push updated prices to WooCommerce if enabled
    try:
        from app.services.woocommerce import get_wc_config, push_prices_to_wc

        wc_conf = await get_wc_config(session)
        if wc_conf.get("enabled") and wc_conf.get("sync_prices_to_wc"):
            wc_updated = await push_prices_to_wc(session)
            logger.info(
                f"Pushed recalculated prices to WooCommerce for {wc_updated} products."
            )
    except Exception as e:
        logger.warning(f"Could not push updated prices to WooCommerce: {e}")

    return updated_count


async def fetch_live_eur_rate() -> Optional[float]:
    """
    Fetch live EUR price in Tomans.
    Primary source: Nobitex EURIRT or EUR/USD calculation.
    """
    headers = {"User-Agent": "Mozilla/5.0 (StoreBot/1.0)", "Accept": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://api.nobitex.ir/v2/orderbook/EURIRT", headers=headers
            )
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


async def get_aed_rate(session: AsyncSession) -> float:
    """Retrieve AED rate in Tomans from DB settings or derive from USD / 3.6725"""
    aed_str = await get_setting_value(session, "aed_rate", "")
    if aed_str:
        try:
            return float(aed_str)
        except ValueError:
            pass
    usd_rate, _, _ = await get_pricing_config(session)
    return round(usd_rate / AED_PEG_RATE, 1)


def convert_product_price(
    product: Product,
    currency: str,
    usd_rate: float,
    eur_rate: float,
    aed_rate: Optional[float] = None,
) -> Tuple[float, str]:
    """
    Returns (raw_amount: float, formatted_display: str) for a product in the requested currency.
    Global profit margin and fees are ALWAYS preserved and applied across all currencies!
    - 'IRT': e.g. (11,400,000.0, '۱۱,۴۰۰,۰۰۰ تومان')
    - 'USD': e.g. (120.00, '$120.00')
    - 'EUR': e.g. (111.11, '€111.11')
    - 'AED': e.g. (440.85, '440.85 AED')
    """
    curr = (currency or "IRT").upper()
    if curr == "USD":
        val = round(product.current_price_irr / (usd_rate or 1.0), 2)
        return val, f"${val:,.2f}"

    elif curr == "EUR":
        val = round(product.current_price_irr / (eur_rate or 1.0), 2)
        return val, f"€{val:,.2f}"

    elif curr == "AED":
        eff_aed = aed_rate or (usd_rate / AED_PEG_RATE) or 1.0
        val = round(product.current_price_irr / eff_aed, 2)
        return val, f"{val:,.2f} AED"

    else:  # IRT (تومان)
        val = float(product.current_price_irr)
        return val, f"{product.current_price_irr:,.0f} تومان"


def format_currency_amount(amount: float, currency: str) -> str:
    """Format any monetary amount in the specified currency"""
    curr = (currency or "IRT").upper()
    if curr == "USD":
        return f"${amount:,.2f}"
    elif curr == "EUR":
        return f"€{amount:,.2f}"
    elif curr == "AED":
        return f"{amount:,.2f} AED"
    else:
        return f"{amount:,.0f} تومان"
