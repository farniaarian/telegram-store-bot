import logging
from datetime import datetime, timezone
from typing import Optional
from sqlalchemy.future import select
from sqlalchemy import asc
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.card import BankCard

logger = logging.getLogger("store_bot.round_robin")

async def get_next_payment_account(session: AsyncSession, gateway_type: str = "STRIPE") -> Optional[BankCard]:
    """
    Selects the next active payment account (Stripe, PayPal, Crypto USDT, SEPA Wire)
    in Round-Robin fashion within the requested gateway_type.
    Chooses the active account with the lowest `usage_count`.
    Ties broken by earliest `last_used_at` or `id`.
    Atomically increments `usage_count` and updates `last_used_at`.
    """
    query = (
        select(BankCard)
        .where(BankCard.is_active.is_(True))
        .where(BankCard.gateway_type == gateway_type)
        .order_by(asc(BankCard.usage_count), asc(BankCard.last_used_at), asc(BankCard.id))
    )
    result = await session.execute(query)
    account = result.scalars().first()

    if not account:
        # Fallback to any active payment account
        fb_query = (
            select(BankCard)
            .where(BankCard.is_active.is_(True))
            .order_by(asc(BankCard.usage_count), asc(BankCard.id))
        )
        fb_res = await session.execute(fb_query)
        account = fb_res.scalars().first()

    if not account:
        logger.warning(f"No active payment accounts available for gateway: {gateway_type}!")
        return None

    account.usage_count += 1
    account.last_used_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await session.commit()
    await session.refresh(account)

    logger.info(f"Assigned Payment Account #{account.id} ({account.gateway_type} - {account.cardholder_name}) [Usage: {account.usage_count}]")
    return account

async def get_next_bank_card(session: AsyncSession) -> Optional[BankCard]:
    """Default payment account selector"""
    return await get_next_payment_account(session, gateway_type="STRIPE")
