import asyncio
import logging
from typing import List, Optional, Tuple, Dict
from pathlib import Path

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile
from sqlalchemy.future import select
from sqlalchemy import func, distinct
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User, CustomerType
from app.models.order import Order

logger = logging.getLogger("store_bot.broadcast")


async def get_audience_counts(session: AsyncSession) -> Dict[str, int]:
    """Calculate potential recipients count for each targeting segment"""
    base_cond = (User.telegram_id.isnot(None), User.is_blocked.is_(False))

    all_q = select(func.count(User.id)).where(*base_cond)
    all_cnt = (await session.execute(all_q)).scalar() or 0

    retail_q = select(func.count(User.id)).where(
        *base_cond, User.customer_type == CustomerType.RETAIL
    )
    retail_cnt = (await session.execute(retail_q)).scalar() or 0

    wholesale_q = select(func.count(User.id)).where(
        *base_cond, User.customer_type == CustomerType.WHOLESALE
    )
    wholesale_cnt = (await session.execute(wholesale_q)).scalar() or 0

    # Users who have placed at least 1 order
    buyers_subq = select(distinct(Order.user_id)).scalar_subquery()
    buyers_q = select(func.count(User.id)).where(*base_cond, User.id.in_(buyers_subq))
    buyers_cnt = (await session.execute(buyers_q)).scalar() or 0

    # Users with positive wallet balance
    wallet_q = select(func.count(User.id)).where(
        *base_cond, User.wallet_balance_irr > 0
    )
    wallet_cnt = (await session.execute(wallet_q)).scalar() or 0

    return {
        "ALL": all_cnt,
        "RETAIL": retail_cnt,
        "WHOLESALE": wholesale_cnt,
        "HAS_ORDERS": buyers_cnt,
        "HAS_WALLET": wallet_cnt,
    }


async def get_audience_users(
    session: AsyncSession, target_type: str, target_user_id: Optional[int] = None
) -> List[User]:
    """Retrieve list of users matching target criteria"""
    base_cond = [User.telegram_id.isnot(None), User.is_blocked.is_(False)]

    if target_type == "DIRECT_USER":
        if not target_user_id:
            return []
        q = select(User).where(User.id == target_user_id, User.telegram_id.isnot(None))
        res = await session.execute(q)
        user = res.scalar_one_or_none()
        return [user] if user else []

    elif target_type == "RETAIL":
        q = select(User).where(*base_cond, User.customer_type == CustomerType.RETAIL)
    elif target_type == "WHOLESALE":
        q = select(User).where(*base_cond, User.customer_type == CustomerType.WHOLESALE)
    elif target_type == "HAS_ORDERS":
        buyers_subq = select(distinct(Order.user_id)).scalar_subquery()
        q = select(User).where(*base_cond, User.id.in_(buyers_subq))
    elif target_type == "HAS_WALLET":
        q = select(User).where(*base_cond, User.wallet_balance_irr > 0)
    else:  # "ALL"
        q = select(User).where(*base_cond)

    res = await session.execute(q)
    return res.scalars().all()


async def send_telegram_broadcast(
    bot: Bot,
    users: List[User],
    text: str,
    photo_path: Optional[str] = None,
    button_text: Optional[str] = None,
    button_url: Optional[str] = None,
) -> Tuple[int, int]:
    """
    Safely dispatches broadcast message to users list with Bot API rate limit protection.
    Returns (sent_count, failed_count).
    """
    if not users:
        return 0, 0

    reply_markup = None
    if button_text and button_url:
        clean_btn_text = button_text.strip()
        clean_btn_url = button_url.strip()
        if clean_btn_text and clean_btn_url:
            reply_markup = InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text=clean_btn_text, url=clean_btn_url)]
                ]
            )

    has_photo = bool(photo_path and Path(photo_path).is_file())

    sent_count = 0
    failed_count = 0

    for idx, user in enumerate(users):
        if not user.telegram_id:
            failed_count += 1
            continue

        try:
            if has_photo:
                photo_file = FSInputFile(photo_path)
                await bot.send_photo(
                    chat_id=user.telegram_id,
                    photo=photo_file,
                    caption=text,
                    parse_mode="HTML",
                    reply_markup=reply_markup,
                )
            else:
                await bot.send_message(
                    chat_id=user.telegram_id,
                    text=text,
                    parse_mode="HTML",
                    reply_markup=reply_markup,
                    disable_web_page_preview=False,
                )
            sent_count += 1
        except Exception as e:
            failed_count += 1
            logger.debug(f"Broadcast failed for user {user.telegram_id}: {e}")

        # Sleep ~40ms to stay within 25-30 msg/sec Telegram rate limit
        await asyncio.sleep(0.04)

    return sent_count, failed_count
