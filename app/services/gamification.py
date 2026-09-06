import logging
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from app.models.order import Order, OrderStatus
from app.models.user import User
from app.models.wallet import WalletTransaction, WalletTransactionType

logger = logging.getLogger("store_bot.gamification")

async def get_loyalty_config(db: AsyncSession) -> dict:
    """
    Returns loyalty/gamification settings dictionary:
    - enabled: bool (default True)
    - spend_per_point_irr: int (default 100,000 Tomans)
    - point_value_irr: int (default 1,000 Tomans)
    - referral_bonus_points: int (default 5 points)
    - min_redeem_points: int (default 1 point)
    """
    from app.services.currency import get_setting_value

    enabled_str = await get_setting_value(db, "loyalty_enabled", "true")
    spend_str = await get_setting_value(db, "loyalty_spend_per_point", "100000")
    val_str = await get_setting_value(db, "loyalty_point_value_irr", "1000")
    ref_bonus_str = await get_setting_value(db, "loyalty_referral_bonus_points", "5")
    min_redeem_str = await get_setting_value(db, "loyalty_min_redeem_points", "1")

    return {
        "enabled": enabled_str.lower() in ["true", "1", "yes"],
        "spend_per_point_irr": max(1000, int(float(spend_str or 100000))),
        "point_value_irr": max(100, int(float(val_str or 1000))),
        "referral_bonus_points": max(0, int(float(ref_bonus_str or 5))),
        "min_redeem_points": max(1, int(float(min_redeem_str or 1))),
    }


async def set_loyalty_config(
    db: AsyncSession,
    enabled: bool,
    spend_per_point_irr: int,
    point_value_irr: int,
    referral_bonus_points: int,
    min_redeem_points: int
):
    from app.services.currency import set_setting_value

    await set_setting_value(db, "loyalty_enabled", "true" if enabled else "false", "فعال/غیرفعال بودن سیستم امتیاز وفاداری")
    await set_setting_value(db, "loyalty_spend_per_point", str(spend_per_point_irr), "مبلغ خرید برای هر ۱ امتیاز (تومان)")
    await set_setting_value(db, "loyalty_point_value_irr", str(point_value_irr), "ارزش ریالی هر امتیاز هنگام تبدیل به کیف پول (تومان)")
    await set_setting_value(db, "loyalty_referral_bonus_points", str(referral_bonus_points), "امتیاز هدیه به معرف در اولین خرید")
    await set_setting_value(db, "loyalty_min_redeem_points", str(min_redeem_points), "حداقل امتیاز مجاز برای نقد کردن")


async def award_loyalty_points(db: AsyncSession, order_or_id) -> int:
    """
    Award loyalty points to a user for a completed order based on dynamic loyalty config.
    Accepts either an Order instance or an integer order_id. Returns awarded points count.
    """
    try:
        config = await get_loyalty_config(db)
        if not config["enabled"]:
            logger.info("Loyalty system is disabled. Skipping points award.")
            return 0

        if isinstance(order_or_id, Order):
            order = order_or_id
        else:
            order = await db.get(Order, int(order_or_id))

        if not order:
            return 0
            
        user = await db.get(User, order.user_id)
        if not user:
            return 0
            
        spend_per_point = config["spend_per_point_irr"]
        points_to_award = int(order.total_amount_irr / spend_per_point) if spend_per_point > 0 else 0
        if points_to_award > 0:
            user.loyalty_points = (user.loyalty_points or 0) + points_to_award
        
        # Check if user was referred by someone and this is their first approved/shipped order
        res = await db.execute(
            select(Order.id).where(Order.user_id == user.id, Order.status.in_([OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]))
        )
        approved_orders = res.scalars().all()
        
        ref_bonus = config["referral_bonus_points"]
        if len(approved_orders) == 1 and user.referrer_id and ref_bonus > 0:
            referrer = await db.get(User, user.referrer_id)
            if referrer:
                referrer.loyalty_points = (referrer.loyalty_points or 0) + ref_bonus
                logger.info(f"Awarded {ref_bonus} referral points to user {referrer.id}")
                
        await db.commit()
        if points_to_award > 0:
            logger.info(f"Awarded {points_to_award} points to user {user.id} for order {order.id}")
        return points_to_award
        
    except Exception as e:
        logger.error(f"Error awarding loyalty points: {e}")
        return 0



async def refund_order_wallet_if_needed(db: AsyncSession, order: Order, reason: str = "") -> bool:
    """
    Refund wallet balance to user if order had wallet_paid_amount_irr > 0 upon rejection or cancellation.
    """
    try:
        if not order or not getattr(order, "wallet_paid_amount_irr", 0) or order.wallet_paid_amount_irr <= 0:
            return False

        user = getattr(order, "user", None)
        if not user and order.user_id:
            user = await db.get(User, order.user_id)
        if not user:
            return False

        refund_amount = order.wallet_paid_amount_irr
        user.wallet_balance_irr = (user.wallet_balance_irr or 0) + refund_amount

        desc = f"استرداد مبلغ کیف پول بابت رد یا لغو سفارش #{order.order_number}"
        if reason:
            desc += f" (علت: {reason})"

        tx = WalletTransaction(
            user_id=user.id,
            amount_irr=refund_amount,
            balance_after_irr=user.wallet_balance_irr,
            transaction_type=WalletTransactionType.ORDER_REFUND.value,
            description=desc,
            order_id=order.id
        )
        db.add(tx)
        order.wallet_paid_amount_irr = 0
        logger.info(f"Refunded {refund_amount} Tomans to user {user.id} for order {order.order_number}")
        return True
    except Exception as e:
        logger.error(f"Error refunding order wallet: {e}")
        return False

