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
    visitor_spend_str = await get_setting_value(db, "visitor_spend_per_point_irr", "100000")
    visitor_pts_str = await get_setting_value(db, "visitor_points_per_unit", "1")

    return {
        "enabled": enabled_str.lower() in ["true", "1", "yes"],
        "spend_per_point_irr": max(1000, int(float(spend_str or 100000))),
        "point_value_irr": max(100, int(float(val_str or 1000))),
        "referral_bonus_points": max(0, int(float(ref_bonus_str or 5))),
        "min_redeem_points": max(1, int(float(min_redeem_str or 1))),
        "visitor_spend_per_point_irr": max(1000, int(float(visitor_spend_str or 100000))),
        "visitor_points_per_unit": max(1, int(float(visitor_pts_str or 1))),
    }


async def set_loyalty_config(
    db: AsyncSession,
    enabled: bool,
    spend_per_point_irr: int,
    point_value_irr: int,
    referral_bonus_points: int,
    min_redeem_points: int,
    visitor_spend_per_point_irr: int = 100000,
    visitor_points_per_unit: int = 1
):
    from app.services.currency import set_setting_value

    await set_setting_value(db, "loyalty_enabled", "true" if enabled else "false", "Loyalty points system status")
    await set_setting_value(db, "loyalty_spend_per_point", str(spend_per_point_irr), "Order spend per 1 loyalty point (USD)")
    await set_setting_value(db, "loyalty_point_value_irr", str(point_value_irr), "Monetary value per point when converting to wallet (USD)")
    await set_setting_value(db, "loyalty_referral_bonus_points", str(referral_bonus_points), "Referral bonus points on first purchase")
    await set_setting_value(db, "loyalty_min_redeem_points", str(min_redeem_points), "Minimum points required to redeem")
    await set_setting_value(db, "visitor_spend_per_point_irr", str(visitor_spend_per_point_irr), "Referral spend amount for visitor bonus")
    await set_setting_value(db, "visitor_points_per_unit", str(visitor_points_per_unit), "Visitor points awarded per spend unit")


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
        
        # Referral reward in points for all approved orders of referred users
        if user.referrer_id:
            try:
                referrer = await db.get(User, user.referrer_id)
                if referrer and referrer.id != user.id:
                    res = await db.execute(
                        select(Order.id).where(
                            Order.user_id == user.id,
                            Order.status.in_([OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value])
                        )
                    )
                    approved_orders = res.scalars().all()

                    ref_pts = 0
                    is_first_order = (len(approved_orders) == 1)

                    if referrer.is_visitor:
                        # Visitors earn points on every order based on dedicated visitor settings
                        visitor_spend = config.get("visitor_spend_per_point_irr") or spend_per_point
                        visitor_pts_unit = config.get("visitor_points_per_unit") or 1
                        spend_pts = int(order.total_amount_irr / visitor_spend) * visitor_pts_unit if visitor_spend > 0 else 0
                        if spend_pts <= 0 and order.total_amount_irr > 0:
                            spend_pts = visitor_pts_unit
                        ref_pts = spend_pts
                        if is_first_order and config.get("referral_bonus_points", 0) > 0:
                            ref_pts += config["referral_bonus_points"]
                    else:
                        # Standard retail referrers receive bonus points on the first approved order
                        if is_first_order and config.get("referral_bonus_points", 0) > 0:
                            ref_pts = config["referral_bonus_points"]

                    if ref_pts > 0:
                        referrer.loyalty_points = (referrer.loyalty_points or 0) + ref_pts
                        logger.info(f"Awarded {ref_pts} referral points to referrer {referrer.id} for order #{order.order_number}")

                        # Telegram notification to referrer
                        if referrer.telegram_id:
                            try:
                                from app.bot.bot_instance import bot
                                sub_name = user.full_name or user.username or "A referred customer"
                                role_badge = " [Affiliate Account] 🤝" if referrer.is_visitor else ""
                                rate_detail = ""
                                if referrer.is_visitor:
                                    v_spend = config.get("visitor_spend_per_point_irr") or spend_per_point
                                    v_pts = config.get("visitor_points_per_unit") or 1
                                    rate_detail = f"\n📊 <b>Reward rate:</b> every ${v_spend:,.2f} spent = {v_pts} points\n"

                                ref_text = (
                                    f"⭐ <b>Referral reward points added to your account!</b>{role_badge}\n"
                                    f"━━━━━━━━━━━━━━━━━━━\n"
                                    f"Your referral (<b>{sub_name}</b>) placed an order of <b>${order.total_amount_irr:,.2f}</b>.{rate_detail}\n"
                                    f"🎁 <b>Points earned:</b> +{ref_pts} pts\n"
                                    f"🌟 <b>Total Points:</b> {referrer.loyalty_points} pts\n"
                                    f"━━━━━━━━━━━━━━━━━━━\n"
                                    f"💡 <i>You can convert your points into wallet credit anytime in the Mini App or account page.</i>"
                                )
                                await bot.send_message(chat_id=referrer.telegram_id, text=ref_text, parse_mode="HTML")
                            except Exception as notif_err:
                                logger.warning(f"Could not notify referrer {referrer.id} of points: {notif_err}")
            except Exception as ref_err:
                logger.error(f"Error calculating referral points for referrer {user.referrer_id}: {ref_err}")
                
        await db.commit()
        if points_to_award > 0:
            logger.info(f"Awarded {points_to_award} points to user {user.id} for order {order.id}")
        return points_to_award
        
    except Exception as e:
        logger.error(f"Error awarding loyalty points: {e}")
        return 0


async def convert_loyalty_points_to_wallet(
    db: AsyncSession,
    user_id: int,
    points_to_convert: int = None
) -> tuple[bool, str, int, int]:
    """
    Converts loyalty points to wallet balance (Toman) for a user.
    Returns (success, message, converted_points, credited_amount_irr).
    """
    try:
        user = await db.get(User, user_id)
        if not user:
            return False, "User not found.", 0, 0

        config = await get_loyalty_config(db)
        if not config["enabled"]:
            return False, "Loyalty system is currently disabled.", 0, 0

        available_points = user.loyalty_points or 0
        if available_points <= 0:
            return False, "You do not have any loyalty points to redeem.", 0, 0

        # If None or <= 0, convert all available points
        if points_to_convert is None or points_to_convert <= 0:
            points_to_convert = available_points

        if points_to_convert > available_points:
            return False, f"Requested points ({points_to_convert}) exceed your available balance ({available_points}).", 0, 0

        min_redeem = config["min_redeem_points"]
        if points_to_convert < min_redeem:
            return False, f"Minimum points required to redeem is {min_redeem} points.", 0, 0

        point_value = config["point_value_irr"]
        credited_irr = int(points_to_convert * point_value)

        # Apply conversion
        user.loyalty_points = available_points - points_to_convert
        user.wallet_balance_irr = (user.wallet_balance_irr or 0) + credited_irr

        tx = WalletTransaction(
            user_id=user.id,
            amount_irr=credited_irr,
            balance_after_irr=user.wallet_balance_irr,
            transaction_type=WalletTransactionType.REDEEM_POINTS.value,
            description=f"Redeemed {points_to_convert} points for ${credited_irr:,.2f} wallet credit"
        )
        db.add(tx)
        await db.commit()

        msg = f"Successfully redeemed {points_to_convert} points into ${credited_irr:,.2f} wallet credit."
        logger.info(f"User {user.id} converted {points_to_convert} points to {credited_irr}.")
        return True, msg, points_to_convert, credited_irr

    except Exception as e:
        logger.error(f"Error converting loyalty points to wallet for user {user_id}: {e}")
        return False, f"Error converting points to wallet credit: {str(e)}", 0, 0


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

        desc = f"Wallet balance refunded for rejected or cancelled order #{order.order_number}"
        if reason:
            desc += f" (Reason: {reason})"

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
        logger.info(f"Refunded {refund_amount} to user {user.id} for order {order.order_number}")
        return True
    except Exception as e:
        logger.error(f"Error refunding order wallet: {e}")
        return False

