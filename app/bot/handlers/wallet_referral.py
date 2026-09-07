import logging
import urllib.parse
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from sqlalchemy.future import select
from sqlalchemy import func

from app.database import get_session_context
from app.models.user import User, CustomerType
from app.models.wallet import WalletTransaction, WalletTransactionType
from app.services.currency import get_setting_value
from app.config import settings

logger = logging.getLogger("store_bot.wallet_referral")
router = Router(name="wallet_referral_router")

@router.message(F.text.in_(["💰 My Wallet", "💰 کیف پول من"]))
async def show_my_wallet(message: Message):
    """Display user wallet balance, tier, and transaction history in USD"""
    tg_id = message.from_user.id
    async with get_session_context() as session:
        res = await session.execute(select(User).where(User.telegram_id == tg_id))
        user = res.scalar_one_or_none()
        if not user:
            await message.answer("User account not found. Please tap /start to begin.")
            return

        balance_usd = float(user.wallet_balance_irr or 0) / 100.0
        role_en = "🏢 Wholesale Partner" if user.customer_type == CustomerType.WHOLESALE.value else "🛒 Retail Customer"

        # Fetch recent 5 transactions
        tx_res = await session.execute(
            select(WalletTransaction)
            .where(WalletTransaction.user_id == user.id)
            .order_by(WalletTransaction.id.desc())
            .limit(5)
        )
        recent_txs = tx_res.scalars().all()

        tx_lines = ""
        if recent_txs:
            tx_lines = "\n\n<b>📜 Recent Transactions:</b>\n"
            for tx in recent_txs:
                tx_usd = float(tx.amount_irr) / 100.0
                sign = "+" if tx_usd > 0 else ""
                color_icon = "🟢" if tx_usd > 0 else "🔴"
                tx_lines += f"• {color_icon} {sign}${tx_usd:,.2f} USD | {tx.description or tx.tx_type}\n"
        else:
            tx_lines = "\n\n<i>No transactions recorded in your wallet yet.</i>"

        text = (
            "💰 <b>Your Store Wallet</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"💳 <b>Current Balance:</b> <code>${balance_usd:,.2f} USD</code>\n"
            f"👤 <b>Account Tier:</b> {role_en}\n"
            f"{tx_lines}\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "💡 <i>You can apply your wallet balance automatically at checkout for any purchase.</i>"
        )

        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="👥 Earn Rewards & Refer Friends", callback_data="show_referral_info")
            ],
            [
                InlineKeyboardButton(text="🛍 Browse Catalog", callback_data="view_categories")
            ]
        ])

        await message.answer(text, reply_markup=kb, parse_mode="HTML")

@router.message(F.text.in_(["👥 Referrals & Rewards", "👥 زیرمجموعه‌گیری و درآمد"]))
async def show_my_referrals(message: Message):
    """Display referral program, personal invite link, and rewards"""
    tg_id = message.from_user.id
    async with get_session_context() as session:
        res = await session.execute(select(User).where(User.telegram_id == tg_id))
        user = res.scalar_one_or_none()
        if not user:
            await message.answer("User account not found. Please tap /start to begin.")
            return

        # Referral settings
        n_pct = float(await get_setting_value(session, "referral_reward_percent", str(settings.DEFAULT_REFERRAL_REWARD_PERCENT)))
        m_lim = int(await get_setting_value(session, "referral_order_limit", str(settings.DEFAULT_REFERRAL_ORDER_LIMIT)))

        # Total invited users
        count_res = await session.execute(
            select(func.count(User.id)).where(User.referrer_id == user.id)
        )
        invited_count = count_res.scalar() or 0

        # Total earnings from referral
        earn_res = await session.execute(
            select(func.coalesce(func.sum(WalletTransaction.amount_irr), 0))
            .where(
                WalletTransaction.user_id == user.id,
                WalletTransaction.tx_type == WalletTransactionType.AFFILIATE_REWARD.value
            )
        )
        total_earned_usd = float(earn_res.scalar() or 0) / 100.0
        balance_usd = float(user.wallet_balance_irr or 0) / 100.0

        bot_info = await message.bot.get_me()
        ref_link = f"https://t.me/{bot_info.username}?start=ref_{user.telegram_id}"

        text = (
            "👥 <b>Affiliate & Referral Rewards</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"Share your personal link! When your friends place an order, you earn "
            f"<b>{n_pct:,.0f}% cash reward from their first {m_lim} orders</b> credited directly to your wallet balance!\n\n"
            f"🔗 <b>Your Exclusive Invite Link:</b>\n"
            f"<code>{ref_link}</code>\n\n"
            "📊 <b>Your Performance:</b>\n"
            f"• <b>Friends Referred:</b> {invited_count}\n"
            f"• <b>Total Rewards Earned:</b> ${total_earned_usd:,.2f} USD\n"
            f"• <b>Current Wallet Balance:</b> ${balance_usd:,.2f} USD\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "🎁 <i>Referral credits can be redeemed instantly toward future purchases.</i>"
        )

        share_msg = urllib.parse.quote("Hey! Check out this awesome online store with worldwide shipping and great prices:")
        share_url = f"https://t.me/share/url?url={ref_link}&text={share_msg}"
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🚀 Share Link with Friends", url=share_url)],
            [InlineKeyboardButton(text="💰 View My Wallet", callback_data="view_wallet_cb")]
        ])

        await message.answer(text, reply_markup=kb, parse_mode="HTML")

@router.callback_query(F.data == "show_referral_info")
async def cb_show_referral_info(query: CallbackQuery):
    await query.message.delete()
    await show_my_referrals(query.message)
    await query.answer()

@router.callback_query(F.data == "view_wallet_cb")
async def cb_view_wallet(query: CallbackQuery):
    await query.message.delete()
    await show_my_wallet(query.message)
    await query.answer()
