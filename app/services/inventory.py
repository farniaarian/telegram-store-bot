import logging
from typing import List, Tuple, Optional
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.product import Product, ProductVariation
from app.models.order import Order, OrderItem

logger = logging.getLogger("store_bot.inventory")

async def check_cart_stock(
    session: AsyncSession,
    cart_items: List[Tuple[int, int, Optional[int]]]
) -> Tuple[bool, str]:
    """
    Validates if all products/variations in the cart have enough stock.
    cart_items is a list of (product_id, requested_qty, Optional[variation_id]).
    Returns (is_valid, error_message).
    """
    for item in cart_items:
        product_id = item[0]
        qty = item[1]
        variation_id = item[2] if len(item) > 2 else None

        product = await session.get(Product, product_id)
        if not product or not product.is_active:
            return False, f"محصول با شناسه {product_id} دیگر در دسترس نیست."

        if variation_id:
            variation = await session.get(ProductVariation, variation_id)
            if not variation or not variation.is_active:
                return False, f"ویژگی انتخابی برای محصول «{product.title}» دیگر در دسترس نیست."
            if variation.stock_quantity < qty:
                return False, f"موجودی «{product.title} ({variation.title})» کافی نیست (موجودی فعلی: {variation.stock_quantity} عدد)."
        else:
            if product.stock_quantity < qty:
                return False, f"موجودی کالای «{product.title}» کافی نیست (موجودی فعلی: {product.stock_quantity} عدد)."

    return True, ""

async def deduct_order_inventory(session: AsyncSession, order_id: int) -> List[Product]:
    """
    Deducts product and variation stock when an order is approved.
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

    # Security & Financial Integrity: prevent double deduction
    if getattr(order, "is_inventory_deducted", False):
        logger.info(f"Inventory already deducted for order #{order.id}. Skipping double deduction.")
        return []

    low_stock_products = []
    for item in order.items:
        if not item.product_id:
            continue
        product = await session.get(Product, item.product_id)

        # If item has a specific variation, deduct from variation stock
        if item.variation_id:
            variation = await session.get(ProductVariation, item.variation_id)
            if variation:
                variation.stock_quantity = max(0, variation.stock_quantity - item.quantity)
                logger.info(f"Deducted {item.quantity} of variation '{variation.title}'. Remaining: {variation.stock_quantity}")
                if variation.stock_quantity <= 2 and product and product not in low_stock_products:
                    low_stock_products.append(product)

        if product:
            product.stock_quantity = max(0, product.stock_quantity - item.quantity)
            logger.info(f"Deducted {item.quantity} of '{product.title}'. Remaining: {product.stock_quantity}")
            if product.stock_quantity <= product.low_stock_threshold and product not in low_stock_products:
                low_stock_products.append(product)

    order.is_inventory_deducted = True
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
    Restores product and variation stock if an approved order is cancelled.
    """
    result = await session.execute(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == order_id)
    )
    order = result.scalar_one_or_none()
    if not order:
        return

    # Only restore if inventory was previously deducted
    if not getattr(order, "is_inventory_deducted", False):
        logger.info(f"Order #{order.id} inventory was not deducted. Skipping restoration.")
        return

    for item in order.items:
        if item.variation_id:
            variation = await session.get(ProductVariation, item.variation_id)
            if variation:
                variation.stock_quantity += item.quantity
                logger.info(f"Restored {item.quantity} of variation '{variation.title}'. New stock: {variation.stock_quantity}")

        if item.product_id:
            product = await session.get(Product, item.product_id)
            if product:
                product.stock_quantity += item.quantity
                logger.info(f"Restored {item.quantity} of '{product.title}'. New stock: {product.stock_quantity}")

    order.is_inventory_deducted = False
    await session.commit()
