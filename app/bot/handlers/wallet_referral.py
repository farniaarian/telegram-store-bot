import logging
import urllib.parse
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from sqlalchemy.future import select
from sqlalchemy import func
from sqlalchemy.orm import selectinload

from app.database import get_session_context
from app.models.user import User, CustomerType
from app.models.wallet import WalletTransaction, WalletTransactionType
from app.models.order import Order, OrderStatus
from app.services.currency import get_setting_value
from app.services.gamification import convert_loyalty_points_to_wallet, get_loyalty_config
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
        loyalty_pts = user.loyalty_points or 0

        if user.is_visitor:
            role_badge = "🤝 Marketing Visitor / Partner"
        elif user.is_wholesale:
            role_badge = "🏢 Wholesale Partner"
        else:
            role_badge = "🛒 Retail Customer"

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
            "💰 <b>Your Store Wallet & Rewards</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"💳 <b>Current Balance:</b> <code>${balance_usd:,.2f} USD</code>\n"
            f"⭐ <b>Loyalty & Reward Points:</b> <code>{loyalty_pts:,} pts</code>\n"
            f"👤 <b>Account Tier:</b> {role_badge}\n"
            f"{tx_lines}\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "💡 <i>You can convert reward points directly into wallet cash balance anytime.</i>"
        )

        buttons = []
        if loyalty_pts > 0:
            buttons.append([InlineKeyboardButton(text="⭐ Convert Points to Wallet", callback_data="convert_points_cb")])
        buttons.append([InlineKeyboardButton(text="👥 Earn Rewards & View Network", callback_data="show_referral_info")])
        buttons.append([InlineKeyboardButton(text="🛍 Browse Catalog", callback_data="view_categories")])

        kb = InlineKeyboardMarkup(inline_keyboard=buttons)
        await message.answer(text, reply_markup=kb, parse_mode="HTML")

@router.message(F.text.in_(["👥 Referrals & Rewards", "👥 زیرمجموعه‌گیری و درآمد"]))
async def show_my_referrals(message: Message):
    """Display referral program, personal invite link, sub-user stats, and transparency"""
    tg_id = message.from_user.id
    async with get_session_context() as session:
        res = await session.execute(select(User).where(User.telegram_id == tg_id))
        user = res.scalar_one_or_none()
        if not user:
            await message.answer("User account not found. Please tap /start to begin.")
            return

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
                WalletTransaction.tx_type.in_([
                    WalletTransactionType.AFFILIATE_REWARD.value,
                    WalletTransactionType.REDEEM_POINTS.value
                ])
            )
        )
        total_earned_usd = float(earn_res.scalar() or 0) / 100.0
        balance_usd = float(user.wallet_balance_irr or 0) / 100.0
        loyalty_pts = user.loyalty_points or 0

        bot_info = await message.bot.get_me()
        ref_link = f"https://t.me/{bot_info.username}?start=ref_{user.telegram_id}"

        role_desc = ""
        if user.is_visitor:
            config = await get_loyalty_config(session)
            v_spend = config.get("visitor_spend_per_point_irr", 100000)
            v_pts = config.get("visitor_points_per_unit", 1)
            v_spend_usd = float(v_spend) / 100.0
            role_desc = (
                "🤝 <b>Partner Status Active:</b>\n"
                f"📊 <b>Reward Rate:</b> For every <b>${v_spend_usd:,.2f} USD</b> ({v_spend:,.0f} Tomans) purchased by your network, you earn <b>{v_pts} reward points</b>!\n\n"
            )

        text = (
            "👥 <b>Affiliate & Referral Network</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"{role_desc}"
            "Share your personal invite link! When invited members place orders, you earn reward points that convert to cash balance.\n\n"
            "🔗 <b>Your Exclusive Invite Link:</b>\n"
            f"<code>{ref_link}</code>\n\n"
            "📊 <b>Your Performance:</b>\n"
            f"• <b>Friends in Network:</b> {invited_count}\n"
            f"• <b>Available Reward Points:</b> {loyalty_pts:,} pts\n"
            f"• <b>Total Cash Redeemed:</b> ${total_earned_usd:,.2f} USD\n"
            f"• <b>Wallet Balance:</b> ${balance_usd:,.2f} USD\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "💡 <i>Tap 'View Sub-Users & Purchases' to inspect your network activity and orders.</i>"
        )

        share_msg = urllib.parse.quote("Check out this awesome store with great products and fast shipping:")
        share_url = f"https://t.me/share/url?url={ref_link}&text={share_msg}"

        buttons = [
            [InlineKeyboardButton(text="🚀 Share Link with Friends", url=share_url)],
            [InlineKeyboardButton(text="👥 View Sub-Users & Purchases", callback_data="view_subusers_cb")]
        ]
        if loyalty_pts > 0:
            buttons.append([InlineKeyboardButton(text="⭐ Convert Points to Wallet Balance", callback_data="convert_points_cb")])
        buttons.append([InlineKeyboardButton(text="💰 View My Wallet", callback_data="view_wallet_cb")])

        kb = InlineKeyboardMarkup(inline_keyboard=buttons)
        await message.answer(text, reply_markup=kb, parse_mode="HTML")

@router.callback_query(F.data == "convert_points_cb")
async def cb_convert_points(query: CallbackQuery):
    """Convert user reward points into wallet cash balance"""
    tg_id = query.from_user.id
    async with get_session_context() as session:
        res = await session.execute(select(User).where(User.telegram_id == tg_id))
        user = res.scalar_one_or_none()
        if not user:
            await query.answer("User account not found.", show_alert=True)
            return

        if not user.loyalty_points or user.loyalty_points <= 0:
            await query.answer("You currently have 0 reward points to convert.", show_alert=True)
            return

        success, msg, converted, credited_irr = await convert_loyalty_points_to_wallet(session, user.id)
        if success:
            credited_usd = float(credited_irr) / 100.0
            alert_msg = f"✅ Successfully converted {converted:,} points to ${credited_usd:,.2f} USD wallet balance!"
            await query.answer(alert_msg, show_alert=True)
            await query.message.delete()
            await show_my_wallet(query.message)
        else:
            await query.answer(msg, show_alert=True)

@router.callback_query(F.data == "view_subusers_cb")
async def cb_view_subusers(query: CallbackQuery):
    """List sub-users and all their purchase history transparently"""
    tg_id = query.from_user.id
    async with get_session_context() as session:
        res = await session.execute(select(User).where(User.telegram_id == tg_id))
        user = res.scalar_one_or_none()
        if not user:
            await query.answer("User not found.", show_alert=True)
            return

        # Fetch sub-users with orders
        sub_res = await session.execute(
            select(User)
            .options(selectinload(User.orders))
            .where(User.referrer_id == user.id)
            .order_by(User.id.desc())
        )
        sub_users = sub_res.scalars().all()

        if not sub_users:
            await query.answer("No referred members in your network yet.", show_alert=True)
            return

        text = (
            "👥 <b>Your Sub-User Network & Orders</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"Total Members: <b>{len(sub_users)}</b>\n\n"
        )

        for idx, su in enumerate(sub_users[:15], 1):
            name = su.full_name or su.username or f"User #{su.id}"
            reg_date = su.created_at.strftime("%Y-%m-%d") if su.created_at else "N/A"
            orders = [o for o in (su.orders or []) if o.status in [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]]
            total_spent = sum(o.total_amount_irr or 0 for o in orders)
            spent_usd = float(total_spent) / 100.0

            text += (
                f"<b>{idx}. {name}</b>\n"
                f"   📅 Joined: {reg_date} | 📦 Completed Orders: {len(orders)}\n"
                f"   💵 Total Purchased: ${spent_usd:,.2f} USD\n"
            )

            if orders:
                for ord_item in orders[:3]:
                    ord_usd = float(ord_item.total_amount_irr or 0) / 100.0
                    ord_date = ord_item.created_at.strftime("%Y-%m-%d") if ord_item.created_at else ""
                    text += f"      • #{ord_item.order_number}: ${ord_usd:,.2f} USD ({ord_date})\n"
            else:
                text += "      <i>(No completed orders yet)</i>\n"
            text += "\n"

        if len(sub_users) > 15:
            text += f"<i>... and {len(sub_users) - 15} more members</i>\n"

        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Back to Referral Program", callback_data="show_referral_info")],
            [InlineKeyboardButton(text="💰 View My Wallet", callback_data="view_wallet_cb")]
        ])

        try:
            await query.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await query.message.answer(text, reply_markup=kb, parse_mode="HTML")
        await query.answer()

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
