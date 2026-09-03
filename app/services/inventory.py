import logging
from typing import List, Tuple
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.product import Product
from app.models.order import Order, OrderItem

logger = logging.getLogger("store_bot.inventory")

async def check_cart_stock(session: AsyncSession, cart_items: List[Tuple[int, int]]) -> Tuple[bool, str]:
    """
    Validates if all products in the cart have enough stock.
    cart_items is a list of (product_id, requested_qty).
    Returns (is_valid, error_message).
    """
    for product_id, qty in cart_items:
        product = await session.get(Product, product_id)
        if not product or not product.is_active:
            return False, f"محصول با شناسه {product_id} دیگر در دسترس نیست."
        if product.stock_quantity < qty:
            return False, f"موجودی کالای «{product.title}» کافی نیست (موجودی فعلی: {product.stock_quantity} عدد)."
    return True, ""

async def deduct_order_inventory(session: AsyncSession, order_id: int) -> List[Product]:
    """
    Deducts product stock when an order is approved.
    Returns list of products that reached low stock or out-of-stock.
    """
    result = await session.execute(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == order_id)
    )
    order = result.scalar_one_or_none()
    if not order:
        return []

    low_stock_products = []
    for item in order.items:
        if not item.product_id:
            continue
        product = await session.get(Product, item.product_id)
        if product:
            product.stock_quantity = max(0, product.stock_quantity - item.quantity)
            logger.info(f"Deducted {item.quantity} of '{product.title}'. Remaining: {product.stock_quantity}")
            
            # If low stock or out of stock, add to alert list
            if product.stock_quantity <= product.low_stock_threshold:
                low_stock_products.append(product)

    await session.commit()

    # Sync with WooCommerce if enabled
    try:
        from app.services.woocommerce import get_wc_config, push_order_to_wc
        wc_conf = await get_wc_config(session)
        if wc_conf.get("enabled"):
            await push_order_to_wc(session, order_id)
    except Exception as e:
        logger.warning(f"Could not push order #{order_id} to WooCommerce: {e}")

    return low_stock_products

async def restore_order_inventory(session: AsyncSession, order_id: int):
    """
    Restores product stock if an approved order is cancelled.
    """
    result = await session.execute(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == order_id)
    )
    order = result.scalar_one_or_none()
    if not order:
        return

    for item in order.items:
        if not item.product_id:
            continue
        product = await session.get(Product, item.product_id)
        if product:
            product.stock_quantity += item.quantity
            logger.info(f"Restored {item.quantity} of '{product.title}'. New stock: {product.stock_quantity}")

    await session.commit()
