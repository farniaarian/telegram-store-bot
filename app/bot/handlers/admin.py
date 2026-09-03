import logging
from datetime import datetime
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from sqlalchemy.future import select
from sqlalchemy import desc, func
from sqlalchemy.orm import selectinload
import jdatetime

from app.config import settings
from app.database import get_session_context
from app.models.order import Order, OrderStatus
from app.models.product import Product
from app.models.card import BankCard
from app.bot.keyboards.inline import get_admin_main_keyboard
from app.services.currency import fetch_live_usd_rate, update_all_product_prices, get_pricing_config
from app.services.reporting import send_daily_sales_report

logger = logging.getLogger("store_bot.admin")
router = Router(name="admin_router")

def is_admin(telegram_id: int) -> bool:
    return telegram_id in settings.admin_ids

@router.message(Command("admin"))
@router.message(F.text == "👑 پنل مدیریت (ادمین)")
async def show_admin_panel(message: Message):
    """Show in-bot admin menu"""
    if not is_admin(message.from_user.id):
        await message.answer("⛔️ شما دسترسی به بخش مدیریت ندارید.")
        return

    async with get_session_context() as session:
        # Quick stats
        today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        pending_res = await session.execute(
            select(func.count(Order.id)).where(Order.status == OrderStatus.PENDING_APPROVAL.value)
        )
        pending_count = pending_res.scalar() or 0

        rate, margin, fee = await get_pricing_config(session)

    text = (
        "👑 <b>پنل مدیریت فروشگاه (تلگرام)</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"⏳ <b>فیش‌های منتظر بررسی:</b> <b>{pending_count} عدد</b>\n"
        f"💵 <b>نرخ جاری دلار:</b> {rate:,.0f} تومان (حاشیه سود: {margin}%)\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "یکی از گزینه‌های زیر را انتخاب نمایید:"
    )
    await message.answer(text, reply_markup=get_admin_main_keyboard())

@router.callback_query(F.data == "admin_stats")
async def cb_admin_stats(query: CallbackQuery):
    if not is_admin(query.from_user.id):
        await query.answer("عدم دسترسی!", show_alert=True)
        return

    async with get_session_context() as session:
        today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)

        # Today orders
        today_res = await session.execute(
            select(Order).where(Order.created_at >= today_start)
        )
        today_orders = today_res.scalars().all()
        today_revenue = sum(o.total_amount_irr for o in today_orders if o.status in [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value])

        # All time
        total_orders_res = await session.execute(select(func.count(Order.id)))
        total_orders_count = total_orders_res.scalar() or 0

        total_rev_res = await session.execute(
            select(func.sum(Order.total_amount_irr)).where(Order.status.in_([OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]))
        )
        total_revenue = total_rev_res.scalar() or 0

    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")
    msg = (
        f"📊 <b>آمار و عملکرد فروشگاه</b>\n"
        f"🗓 {j_now}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🔹 <b>سفارش‌های امروز:</b> {len(today_orders)}\n"
        f"💰 <b>درآمد امروز:</b> <b>{today_revenue:,.0f} تومان</b>\n\n"
        f"🔹 <b>کل سفارش‌های ثبت‌شده:</b> {total_orders_count}\n"
        f"💎 <b>مجموع کل فروش تاریخ:</b> <b>{total_revenue:,.0f} تومان</b>\n"
        f"━━━━━━━━━━━━━━━━━━━"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 بازگشت به منوی ادمین", callback_data="admin_home")]
    ])
    await query.message.edit_text(msg, reply_markup=kb)
    await query.answer()

@router.callback_query(F.data == "admin_pending_receipts")
async def cb_admin_pending_receipts(query: CallbackQuery):
    if not is_admin(query.from_user.id):
        await query.answer("عدم دسترسی!", show_alert=True)
        return

    async with get_session_context() as session:
        res = await session.execute(
            select(Order)
            .options(selectinload(Order.user), selectinload(Order.bank_card))
            .where(Order.status == OrderStatus.PENDING_APPROVAL.value)
            .order_by(desc(Order.created_at))
            .limit(5)
        )
        orders = res.scalars().all()

    if not orders:
        await query.answer("هیچ فیشی در انتظار تایید وجود ندارد! 🎉", show_alert=True)
        return

    await query.answer()
    for o in orders:
        j_date = jdatetime.datetime.fromgregorian(datetime=o.created_at).strftime("%Y/%m/%d %H:%M")
        card_text = f"{o.bank_card.bank_name} ({o.bank_card.cardholder_name})" if o.bank_card else "نامشخص"
        text = (
            f"🧾 <b>سفارش:</b> <code>{o.order_number}</code>\n"
            f"👤 مشتری: {o.shipping_full_name} (@{o.user.username if o.user else ''})\n"
            f"💰 مبلغ: <b>{o.total_amount_irr:,.0f} تومان</b>\n"
            f"💳 کارت واریز: {card_text}\n"
            f"🗓 زمان: {j_date}"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ تایید فیش", callback_data=f"approve_rcpt:{o.id}"),
                InlineKeyboardButton(text="❌ رد فیش", callback_data=f"reject_rcpt:{o.id}")
            ]
        ])
        await query.message.answer(text, reply_markup=kb)

@router.callback_query(F.data == "admin_stock_alerts")
async def cb_admin_stock_alerts(query: CallbackQuery):
    if not is_admin(query.from_user.id):
        await query.answer("عدم دسترسی!", show_alert=True)
        return

    async with get_session_context() as session:
        res = await session.execute(
            select(Product).where(Product.stock_quantity <= Product.low_stock_threshold, Product.is_active.is_(True))
        )
        prods = res.scalars().all()

    if not prods:
        await query.answer("تمام محصولات دارای موجودی کافی هستند! ✅", show_alert=True)
        return

    lines = ["⚠️ <b>لیست کالاهای رو به اتمام / ناموجود:</b>\n━━━━━━━━━━━━━━━━━━━"]
    for p in prods:
        badge = "🚨 صفر (ناموجود)" if p.stock_quantity == 0 else f"{p.stock_quantity} عدد"
        lines.append(f"▫️ <b>{p.title}</b>\n   موجودی: {badge} (حداقل آستانه: {p.low_stock_threshold})\n   قیمت: {p.current_price_irr:,.0f} ت")

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 بازگشت", callback_data="admin_home")]
    ])
    await query.message.edit_text("\n".join(lines), reply_markup=kb)
    await query.answer()

@router.callback_query(F.data == "admin_update_dollar")
async def cb_admin_update_dollar(query: CallbackQuery):
    if not is_admin(query.from_user.id):
        await query.answer("عدم دسترسی!", show_alert=True)
        return

    await query.answer("در حال استعلام نرخ روز و آپدیت قیمت‌ها...")
    live_rate = await fetch_live_usd_rate()

    async with get_session_context() as session:
        count = await update_all_product_prices(session, new_rate=live_rate)
        rate, margin, _ = await get_pricing_config(session)

    rate_text = f"{live_rate:,.0f} تومان" if live_rate else f"{rate:,.0f} تومان (تنظیمات)"
    msg = (
        f"✅ <b>به‌روزرسانی قیمت‌ها با موفقیت انجام شد!</b>\n\n"
        f"💵 نرخ دلار اعمال شده: <b>{rate_text}</b>\n"
        f"📈 درصد سود فرمول: {margin}%\n"
        f"🔄 تعداد محصولات بازنویسی شده: <b>{count} کالا</b>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 بازگشت", callback_data="admin_home")]
    ])
    await query.message.edit_text(msg, reply_markup=kb)

@router.callback_query(F.data == "admin_cards_info")
async def cb_admin_cards_info(query: CallbackQuery):
    if not is_admin(query.from_user.id):
        await query.answer("عدم دسترسی!", show_alert=True)
        return

    async with get_session_context() as session:
        res = await session.execute(select(BankCard).order_by(BankCard.id))
        cards = res.scalars().all()

    if not cards:
        await query.answer("هیچ کارت بانکی در سیستم تعریف نشده است.", show_alert=True)
        return

    lines = ["💳 <b>وضعیت کارت‌های بانکی Round-Robin:</b>\n━━━━━━━━━━━━━━━━━━━"]
    for c in cards:
        status_icon = "🟢 فعال" if c.is_active else "🔴 غیرفعال"
        lines.append(
            f"🏦 <b>{c.bank_name} - {c.cardholder_name}</b>\n"
            f"   شماره: <code>{c.card_number}</code>\n"
            f"   وضعیت: {status_icon} | دفعات ارجاع: {c.usage_count} بار\n"
        )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 بازگشت", callback_data="admin_home")]
    ])
    await query.message.edit_text("\n".join(lines), reply_markup=kb)
    await query.answer()

@router.callback_query(F.data == "admin_send_report")
async def cb_admin_send_report(query: CallbackQuery):
    if not is_admin(query.from_user.id):
        await query.answer("عدم دسترسی!", show_alert=True)
        return

    async with get_session_context() as session:
        await send_daily_sales_report(query.bot, session)

    await query.answer("گزارش فروش با موفقیت به تاپیک سوپرگروه ارسال شد! 🚀", show_alert=True)

@router.callback_query(F.data == "admin_home")
async def cb_admin_home(query: CallbackQuery):
    if not is_admin(query.from_user.id):
        await query.answer("عدم دسترسی!", show_alert=True)
        return
    await show_admin_panel(query.message)
    await query.answer()
