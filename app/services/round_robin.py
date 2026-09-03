import logging
from datetime import datetime
from typing import Optional
from sqlalchemy.future import select
from sqlalchemy import asc
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.card import BankCard

logger = logging.getLogger("store_bot.round_robin")

async def get_next_bank_card(session: AsyncSession) -> Optional[BankCard]:
    """
    Selects the next active bank card in Round-Robin fashion.
    Chooses the active card with the lowest `usage_count`.
    Ties broken by earliest `last_used_at` or `id`.
    Atomically increments `usage_count` and updates `last_used_at`.
    """
    query = (
        select(BankCard)
        .where(BankCard.is_active.is_(True))
        .order_by(asc(BankCard.usage_count), asc(BankCard.last_used_at), asc(BankCard.id))
    )
    result = await session.execute(query)
    card = result.scalars().first()

    if not card:
        logger.warning("No active bank cards available in the system!")
        return None

    card.usage_count += 1
    card.last_used_at = datetime.utcnow()
    await session.commit()
    await session.refresh(card)

    logger.info(f"Assigned Card #{card.id} ({card.bank_name} - {card.cardholder_name}) [Usage: {card.usage_count}]")
    return card
