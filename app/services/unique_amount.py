import random
from datetime import datetime, timezone, timedelta
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.models.order import Order, OrderStatus
from app.config import settings


async def allocate_unique_payment_delta(
    session: AsyncSession, base_amount_irr: int, bank_card_id: Optional[int] = None
) -> int:
    """
    Allocate a small unique Toman suffix (e.g. 10 to 99 Tomans) for card-to-card orders
    so that concurrent orders with the same base price can be matched 100% uniquely via Bank SMS.
    """
    if not getattr(settings, "BANK_SMS_AUTO_VERIFY_ENABLED", True):
        return 0

    if base_amount_irr <= 0:
        return 0

    # Look back within match window
    window_minutes = getattr(settings, "BANK_SMS_MATCH_WINDOW_MINUTES", 60)
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        minutes=window_minutes
    )

    query = select(Order).where(
        Order.status.in_(
            [OrderStatus.PENDING_PAYMENT.value, OrderStatus.PENDING_APPROVAL.value]
        ),
        Order.created_at >= cutoff,
    )
    if bank_card_id:
        query = query.where(Order.bank_card_id == bank_card_id)

    res = await session.execute(query)
    pending_orders = res.scalars().all()

    used_deltas = set()
    for o in pending_orders:
        base_of_order = o.total_amount_irr - (o.payment_delta_irr or 0)
        if base_of_order == base_amount_irr:
            used_deltas.add(o.payment_delta_irr or 0)

    # Candidate deltas between 11 and 99
    available_deltas = [d for d in range(11, 100) if d not in used_deltas]
    if not available_deltas:
        # Fallback to 101-999 if 11-99 exhausted
        available_deltas = [d for d in range(101, 1000) if d not in used_deltas]

    if available_deltas:
        return random.choice(
            available_deltas[:10]
        )  # Pick randomly from the first 10 lowest available
    return random.randint(11, 99)
