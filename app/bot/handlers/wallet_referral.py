import logging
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

@router.message(F.text == "💰 کیف پول من")
async def show_my_wallet(message: Message):
    """Display user wallet balance, role, and transaction history"""
    tg_id = message.from_user.id
    async with get_session_context() as session:
        res = await session.execute(select(User).where(User.telegram_id == tg_id))
        user = res.scalar_one_or_none()
        if not user:
            await message.answer("کاربر یافت نشد. لطفاً دستور /start را ارسال فرمایید.")
            return

        balance = user.wallet_balance_irr or 0
        role_fa = "🏢 عمده‌فروش / همکار" if user.customer_type == CustomerType.WHOLESALE.value else "🛒 مشتری عادی"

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
            tx_lines = "\n\n<b>📜 آخرین تراکنش‌های کیف پول:</b>\n"
            for tx in recent_txs:
                sign = "+" if tx.amount_irr > 0 else ""
                color_icon = "🟢" if tx.amount_irr > 0 else "🔴"
                tx_lines += f"• {color_icon} {sign}{tx.amount_irr:,.0f} تومان | {tx.description or tx.tx_type}\n"
        else:
            tx_lines = "\n\n<i>هنوز تراکنشی در کیف پول شما ثبت نشده است.</i>"

        text = (
            f"💰 <b>کیف پول کاربری شما</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"💳 <b>موجودی فعلی:</b> <code>{balance:,.0f} تومان</code>\n"
            f"👤 <b>سطح حساب:</b> {role_fa}\n"
            f"{tx_lines}\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"💡 <i>از موجودی کیف پول خود می‌توانید هنگام خرید در ربات یا مینی‌اپ بدون نیاز به ارسال فیش استفاده فرمایید.</i>"
        )

        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="👥 کسب درآمد با معرفی دوستان", callback_data="show_referral_info")
            ],
            [
                InlineKeyboardButton(text="🛍 مشاهده محصولات و خرید", callback_data="open_catalog")
            ]
        ])

        await message.answer(text, reply_markup=kb, parse_mode="HTML")

@router.message(F.text == "👥 زیرمجموعه‌گیری و درآمد")
async def show_my_referrals(message: Message):
    """Display referral program, personal invite link, and rewards"""
    tg_id = message.from_user.id
    async with get_session_context() as session:
        res = await session.execute(select(User).where(User.telegram_id == tg_id))
        user = res.scalar_one_or_none()
        if not user:
            await message.answer("کاربر یافت نشد. لطفاً دستور /start را ارسال فرمایید.")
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
        total_earned = earn_res.scalar() or 0

        bot_info = await message.bot.get_me()
        ref_link = f"https://t.me/{bot_info.username}?start=ref_{user.telegram_id}"

        text = (
            f"👥 <b>سامانه بازاریابی و کسب درآمد (دعوت از دوستان)</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"با اشتراک‌گذاری لینک اختصاصی خود، به ازای هر خریدی که دوستانتان انجام دهند، "
            f"<b>{n_pct}٪ از مبلغ {m_lim} سفارش اول آن‌ها</b> به عنوان پاداش نقدی مستقیماً به کیف پول شما واریز می‌شود!\n\n"
            f"🔗 <b>لینک اختصاصی دعوت شما:</b>\n"
            f"<code>{ref_link}</code>\n\n"
            f"📊 <b>گزارش عملکرد شما:</b>\n"
            f"• <b>تعداد کاربران دعوت‌شده:</b> {invited_count} نفر\n"
            f"• <b>مجموع درآمد و پاداش واریزی:</b> {int(total_earned):,.0f} تومان\n"
            f"• <b>موجودی فعلی کیف پول:</b> {user.wallet_balance_irr:,.0f} تومان\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"🎁 <i>پاداش‌های حاصل از زیرمجموعه‌گیری بلافاصله قابل استفاده برای خرید کالا در فروشگاه می‌باشند.</i>"
        )

        share_url = f"https://t.me/share/url?url={ref_link}&text={encode_share_text()}"
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🚀 اشتراک‌گذاری لینک با دوستان", url=share_url)],
            [InlineKeyboardButton(text="💰 مشاهده کیف پول من", callback_data="view_wallet_cb")]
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

def encode_share_text() -> str:
    import urllib.parse
    msg = "سلام! برای خرید مستقیم و با قیمت روز، وارد این فروشگاه شو:"
    return urllib.parse.quote(msg)
