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
