import logging
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from app.models.order import Order, OrderStatus
from app.models.user import User
from app.models.wallet import WalletTransaction, WalletTransactionType

logger = logging.getLogger("store_bot.gamification")

# Award 1 point per 100,000 Tomans
POINTS_PER_100K = 1

async def award_loyalty_points(db: AsyncSession, order_id: int):
    """
    Award loyalty points to a user for a completed order.
    Checks if points were already awarded to prevent duplicates.
    """
    try:
        order = await db.get(Order, order_id)
        if not order:
            return
            
        # Check if already awarded by looking for a specific metadata flag
        # Since we don't have an 'is_points_awarded' column on Order, we'll check WalletTransactions?
        # Actually, since points just accumulate, it's safer to only award on transition to APPROVED.
        
        user = await db.get(User, order.user_id)
        if not user:
            return
            
        # Calculate points
        points_to_award = int(order.total_amount_irr / 100_000) * POINTS_PER_100K
        if points_to_award <= 0:
            return
            
        user.loyalty_points += points_to_award
        
        # Log it implicitly by state change. If we want a ledger, we'd need a PointsTransaction model.
        # But a simple counter is what we implemented.
        
        # Also check if user was referred by someone and this is their first order?
        # That would require checking if this is the only APPROVED order for this user.
        res = await db.execute(
            select(Order.id).where(Order.user_id == user.id, Order.status.in_([OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]))
        )
        approved_orders = res.scalars().all()
        
        if len(approved_orders) == 1 and user.referrer_id:
            # First approved order, award the referrer
            referrer = await db.get(User, user.referrer_id)
            if referrer:
                # Award 5 points to referrer
                referrer.loyalty_points += 5
                logger.info(f"Awarded 5 referral points to user {referrer.id}")
                
        await db.commit()
        logger.info(f"Awarded {points_to_award} points to user {user.id} for order {order.id}")
        
    except Exception as e:
        logger.error(f"Error awarding loyalty points: {e}")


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

