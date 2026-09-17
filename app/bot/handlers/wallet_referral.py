import logging
import urllib.parse
from aiogram import Router, F
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from sqlalchemy import func

from app.database import get_session_context
from app.models.user import User
from app.models.order import Order, OrderStatus
from app.models.wallet import WalletTransaction
from app.services.gamification import (
    get_loyalty_config,
    convert_loyalty_points_to_wallet,
)

logger = logging.getLogger("store_bot.wallet_referral")
router = Router(name="wallet_referral_router")


@router.message(F.text == "💰 کیف پول من")
async def show_my_wallet(message: Message):
    """Display user wallet balance, role, loyalty points, and transaction history"""
    tg_id = message.from_user.id
    async with get_session_context() as session:
        res = await session.execute(select(User).where(User.telegram_id == tg_id))
        user = res.scalar_one_or_none()
        if not user:
            await message.answer("کاربر یافت نشد. لطفاً دستور /start را ارسال فرمایید.")
            return

        balance = user.wallet_balance_irr or 0
        points = user.loyalty_points or 0
        loyalty_cfg = await get_loyalty_config(session)
        points_cash = points * loyalty_cfg["point_value_irr"]
        role_fa = user.role_title_fa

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

        visitor_extra = ""
        if user.is_visitor:
            visitor_extra = "\n🤝 <b>شما ویزیتور فروشگاه هستید:</b> قیمت‌های ویژه همکاری برای شما محاسبه می‌شود و از خریدهای زیرمجموعه‌تان امتیاز کسب می‌کنید.\n"

        text = (
            f"💰 <b>کیف پول و امتیازات شما</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"💳 <b>موجودی نقد کیف پول:</b> <code>{balance:,.0f} تومان</code>\n"
            f"💎 <b>امتیاز وفاداری و بازاریابی:</b> <code>{points:,} امتیاز</code> (معادل {points_cash:,.0f} تومان)\n"
            f"👤 <b>سطح حساب:</b> {role_fa}\n"
            f"{visitor_extra}"
            f"{tx_lines}\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"💡 <i>از موجودی کیف پول می‌توانید جهت تسویه آنی سفارشات بدون نیاز به فیش بانکی استفاده فرمایید.</i>"
        )

        buttons = []
        if points >= loyalty_cfg["min_redeem_points"]:
            buttons.append(
                [
                    InlineKeyboardButton(
                        text="⚡ تبدیل امتیازات به موجودی نقد",
                        callback_data="convert_points_cb",
                    )
                ]
            )

        buttons.extend(
            [
                [
                    InlineKeyboardButton(
                        text="👥 سامانه زیرمجموعه‌گیری و درآمد",
                        callback_data="show_referral_info",
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="🛍 مشاهده محصولات و خرید", callback_data="open_catalog"
                    )
                ],
            ]
        )

        kb = InlineKeyboardMarkup(inline_keyboard=buttons)
        await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.message(F.text == "👥 زیرمجموعه‌گیری و درآمد")
async def show_my_referrals(message: Message):
    """Display referral program, sub-users, invite link, and points reward system"""
    tg_id = message.from_user.id
    async with get_session_context() as session:
        res = await session.execute(select(User).where(User.telegram_id == tg_id))
        user = res.scalar_one_or_none()
        if not user:
            await message.answer("کاربر یافت نشد. لطفاً دستور /start را ارسال فرمایید.")
            return

        loyalty_cfg = await get_loyalty_config(session)
        points = user.loyalty_points or 0
        points_cash = points * loyalty_cfg["point_value_irr"]

        # Total invited users
        count_res = await session.execute(
            select(func.count(User.id)).where(User.referrer_id == user.id)
        )
        invited_count = count_res.scalar() or 0

        # Total approved orders from sub-users
        sub_orders_res = await session.execute(
            select(
                func.count(Order.id), func.coalesce(func.sum(Order.total_amount_irr), 0)
            )
            .join(User, Order.user_id == User.id)
            .where(
                User.referrer_id == user.id,
                Order.status.in_(
                    [
                        OrderStatus.APPROVED.value,
                        OrderStatus.SHIPPED.value,
                        OrderStatus.COMPLETED.value,
                    ]
                ),
            )
        )
        sub_orders_count, sub_orders_total_spend = sub_orders_res.first() or (0, 0)

        bot_info = await message.bot.get_me()
        ref_link = f"https://t.me/{bot_info.username}?start=ref_{user.telegram_id}"

        role_banner = ""
        if user.is_visitor:
            v_spend = loyalty_cfg.get("visitor_spend_per_point_irr", 100000)
            v_pts = loyalty_cfg.get("visitor_points_per_unit", 1)
            role_banner = (
                "🤝 <b>پنل اختصاصی همکار ویزیتور:</b>\n"
                f"📊 <b>نرخ پاداش اختصاصی:</b> به ازای هر <b>{v_spend:,.0f} تومان</b> خرید زیرمجموعه‌ها، <b>{v_pts} امتیاز</b> نقدشونده دریافت می‌کنید.\n"
                "شما دسترسی کامل به شبکه بازاریابی و لیست خریدهای زیرمجموعه خود دارید و هر زمان بخواهید با یک دکمه امتیازات را به موجودی کیف پول تبدیل فرمایید.\n\n"
            )

        text = (
            f"👥 <b>سامانه بازاریابی و زیرمجموعه‌گیری</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"{role_banner}"
            f"با اشتراک‌گذاری لینک اختصاصی خود، هر کاربری که وارد ربات شود زیرمجموعه شما خواهد بود و به ازای خریدهای او، <b>امتیاز نقدی</b> به حساب شما افزوده می‌شود.\n\n"
            f"🔗 <b>لینک اختصاصی دعوت شما:</b>\n"
            f"<code>{ref_link}</code>\n\n"
            f"📊 <b>گزارش عملکرد شبکه شما:</b>\n"
            f"• <b>تعداد زیرمجموعه‌ها:</b> {invited_count} نفر\n"
            f"• <b>تعداد کل خریدهای زیرمجموعه:</b> {sub_orders_count} سفارش\n"
            f"• <b>مجموع مبالغ خرید زیرمجموعه‌ها:</b> {int(sub_orders_total_spend):,.0f} تومان\n"
            f"• <b>امتیاز فعلی شما:</b> <code>{points:,} امتیاز</code> (ارزش نقد: {points_cash:,.0f} تومان)\n"
            f"• <b>موجودی کیف پول:</b> <code>{user.wallet_balance_irr:,.0f} تومان</code>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"💡 <i>امتیازات شما تاریخ انقضا ندارند و با کلیک بر روی دکمه زیر به موجودی کیف پول تبدیل می‌شوند.</i>"
        )

        share_url = f"https://t.me/share/url?url={ref_link}&text={encode_share_text()}"
        buttons = [
            [InlineKeyboardButton(text="🚀 اشتراک‌گذاری لینک با دوستان", url=share_url)],
            [
                InlineKeyboardButton(
                    text="📋 مشاهده زیرمجموعه‌ها و خریدها",
                    callback_data="view_subusers_cb",
                )
            ],
        ]
        if points >= loyalty_cfg["min_redeem_points"]:
            buttons.append(
                [
                    InlineKeyboardButton(
                        text="⚡ تبدیل امتیازات به کیف پول",
                        callback_data="convert_points_cb",
                    )
                ]
            )

        buttons.append(
            [
                InlineKeyboardButton(
                    text="💰 مشاهده کیف پول من", callback_data="view_wallet_cb"
                )
            ]
        )

        kb = InlineKeyboardMarkup(inline_keyboard=buttons)
        await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data == "view_subusers_cb")
async def cb_view_subusers(query: CallbackQuery):
    """Shows transparent list of sub-users and their individual order details"""
    tg_id = query.from_user.id
    async with get_session_context() as session:
        u_res = await session.execute(select(User).where(User.telegram_id == tg_id))
        user = u_res.scalar_one_or_none()
        if not user:
            await query.answer("کاربر یافت نشد.", show_alert=True)
            return

        # Fetch sub-users with orders
        ref_res = await session.execute(
            select(User)
            .options(selectinload(User.orders))
            .where(User.referrer_id == user.id)
            .order_by(User.id.desc())
            .limit(20)
        )
        sub_users = ref_res.scalars().all()

        if not sub_users:
            await query.answer(
                "شما هنوز زیرمجموعه‌ای ندارید. لینک دعوت خود را به اشتراک بگذارید!",
                show_alert=True,
            )
            return

        lines = [
            f"📋 <b>لیست زیرمجموعه‌ها و جزئیات خریدها ({len(sub_users)} نفر اخیر):</b>\n",
            "━━━━━━━━━━━━━━━━━━━\n",
        ]

        for su in sub_users:
            su_name = su.full_name or f"User_{su.telegram_id}"
            user_handle = f" (@{su.username})" if su.username else ""
            approved_orders = [
                o
                for o in (su.orders or [])
                if o.status
                in [
                    OrderStatus.APPROVED.value,
                    OrderStatus.SHIPPED.value,
                    OrderStatus.COMPLETED.value,
                ]
            ]
            total_spend = sum(o.total_amount_irr or 0 for o in approved_orders)

            lines.append(f"👤 <b>{su_name}</b>{user_handle}\n")
            lines.append(
                f"   • شناسه: <code>{su.telegram_id}</code> | تعداد خرید: {len(approved_orders)}\n"
            )
            lines.append(f"   • مجموع خرید: <b>{total_spend:,.0f} تومان</b>\n")

            if approved_orders:
                lines.append("   📦 <i>ریز خریدها:</i>\n")
                for ord_item in approved_orders[:3]:  # show up to 3 recent orders
                    lines.append(
                        f"      ▫️ #{ord_item.order_number}: {ord_item.total_amount_irr:,.0f} تومان ({ord_item.created_at_fa})\n"
                    )
            else:
                lines.append("   <i>هنوز سفارشی ثبت نکرده است.</i>\n")
            lines.append("───────────────────\n")

        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="⚡ تبدیل امتیازات به کیف پول",
                        callback_data="convert_points_cb",
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="🔙 بازگشت به زیرمجموعه‌گیری",
                        callback_data="show_referral_info",
                    )
                ],
            ]
        )

        await query.message.edit_text(
            "".join(lines), reply_markup=kb, parse_mode="HTML"
        )
        await query.answer()


@router.callback_query(F.data == "convert_points_cb")
async def cb_convert_points(query: CallbackQuery):
    """Converts user's loyalty points to wallet cash balance"""
    tg_id = query.from_user.id
    async with get_session_context() as session:
        u_res = await session.execute(select(User).where(User.telegram_id == tg_id))
        user = u_res.scalar_one_or_none()
        if not user:
            await query.answer("کاربر یافت نشد.", show_alert=True)
            return

        success, msg, converted, credited_irr = await convert_loyalty_points_to_wallet(
            db=session, user_id=user.id
        )

        if not success:
            await query.answer(f"⚠️ {msg}", show_alert=True)
            return

        await query.answer(
            f"✅ {converted:,} امتیاز شما با موفقیت به {credited_irr:,.0f} تومان موجودی کیف پول تبدیل شد!",
            show_alert=True,
        )

        # Refresh and show wallet
        await session.refresh(user)
        try:
            await query.message.delete()
        except Exception:
            pass
        await show_my_wallet(query.message)


@router.callback_query(F.data == "show_referral_info")
async def cb_show_referral_info(query: CallbackQuery):
    try:
        await query.message.delete()
    except Exception:
        pass
    await show_my_referrals(query.message)
    await query.answer()


@router.callback_query(F.data == "view_wallet_cb")
async def cb_view_wallet(query: CallbackQuery):
    try:
        await query.message.delete()
    except Exception:
        pass
    await show_my_wallet(query.message)
    await query.answer()


def encode_share_text() -> str:
    msg = "سلام! برای خرید مستقیم و با قیمت روز، وارد این فروشگاه شو:"
    return urllib.parse.quote(msg)
