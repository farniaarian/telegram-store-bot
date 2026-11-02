import uuid
from datetime import datetime, timezone
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.user import User
from app.models.order import Order, OrderItem, OrderStatus, infer_delivery_type_from_title
from app.models.wallet import WalletTransaction, WalletTransactionType


async def process_full_wallet_payment(
    session: AsyncSession,
    user: User,
    items: list[dict],
    items_total: float,
    final_total: float,
    data: dict,
) -> Order:
    """Processes an order that is fully paid via the user's wallet balance."""
    user.wallet_balance_irr -= final_total

    order_num = f"ORD-{datetime.now(timezone.utc).replace(tzinfo=None).strftime('%y%m%d')}-{uuid.uuid4().hex[:6].upper()}"

    new_order = Order(
        order_number=order_num,
        user_id=user.id,
        bank_card_id=None,
        currency="USD",
        payment_gateway_type="WALLET",
        payment_account_identifier="User Wallet",
        total_amount_currency=0.0,
        total_amount_irr=final_total,
        items_total_irr=items_total,
        discount_amount_irr=data.get("discount_amount", 0),
        coupon_id=data.get("coupon_id"),
        coupon_code=data.get("coupon_code"),
        wallet_paid_amount_irr=final_total,
        shipping_cost_irr=data.get("shipping_cost", 0),
        shipping_method_id=data.get("shipping_method_id"),
        shipping_method_title=data.get("shipping_method_title"),
        delivery_type=infer_delivery_type_from_title(data.get("shipping_method_title")),
        status=OrderStatus.PENDING_APPROVAL.value,
        is_wholesale=any(it.get("is_wholesale") for it in items),
        shipping_full_name=data.get("shipping_name") or user.full_name,
        shipping_phone=data.get("shipping_phone") or user.phone_number,
        shipping_address=data.get("shipping_address") or user.address,
        shipping_postal_code=data.get("shipping_postal_code") or user.postal_code,
        shipping_latitude=data.get("shipping_latitude"),
        shipping_longitude=data.get("shipping_longitude"),
        shipping_location_url=data.get("shipping_location_url"),
    )
    session.add(new_order)
    await session.flush()

    w_tx = WalletTransaction(
        user_id=user.id,
        amount_irr=-final_total,
        balance_after_irr=user.wallet_balance_irr,
        tx_type=WalletTransactionType.ORDER_PAYMENT.value,
        order_id=new_order.id,
        description=f"Full payment for order {order_num} via wallet",
    )
    session.add(w_tx)

    for it in items:
        session.add(
            OrderItem(
                order_id=new_order.id,
                product_id=it["product_id"],
                variation_id=it.get("variation_id"),
                variation_title=it.get("variation_title"),
                product_title=it["title"],
                quantity=it["quantity"],
                unit_price_irr=it["unit_price"],
                total_price_irr=it["total_price"],
                is_wholesale_price=it.get("is_wholesale", False),
            )
        )
    return new_order
