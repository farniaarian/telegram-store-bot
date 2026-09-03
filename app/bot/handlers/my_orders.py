import logging
from aiogram import Router, F
from aiogram.types import Message
from sqlalchemy.future import select
from sqlalchemy import desc
from sqlalchemy.orm import selectinload
import jdatetime

from app.database import get_session_context
from app.models.user import User
from app.models.order import Order, OrderStatus

logger = logging.getLogger("store_bot.my_orders")
router = Router(name="my_orders_router")

@router.message(F.text.in_(["📦 پیگیری سفارش‌ها", "📦 پیگیری سفارش‌های من", "پیگیری سفارش", "پیگیری سفارشات"]))
async def show_my_orders(message: Message):
    """List recent orders placed by this customer"""
    async with get_session_context() as session:
        user_res = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = user_res.scalar_one_or_none()
        if not user:
            await message.answer(
                "📦 <b>شما هنوز هیچ سفارشی در فروشگاه ثبت نکرده‌اید!</b>\n\n"
                "پس از ثبت اولین خرید، می‌توانید وضعیت پرداخت و ارسال مرسوله خود را در اینجا پیگیری کنید.\n\n"
                "🛍 برای شروع خرید، از دکمه «<b>🛍 کاتالوگ محصولات</b>» استفاده فرمایید.",
                parse_mode="HTML"
            )
            return

        orders_res = await session.execute(
            select(Order)
            .options(selectinload(Order.items))
            .where(Order.user_id == user.id)
            .order_by(desc(Order.created_at))
            .limit(10)
        )
        orders = orders_res.scalars().all()

        if not orders:
            await message.answer(
                "📦 <b>شما هنوز هیچ سفارشی در فروشگاه ثبت نکرده‌اید!</b>\n\n"
                "پس از ثبت اولین خرید، می‌توانید وضعیت پرداخت و ارسال مرسوله خود را در اینجا پیگیری کنید.\n\n"
                "🛍 برای شروع خرید، از دکمه «<b>🛍 کاتالوگ محصولات</b>» استفاده فرمایید.",
                parse_mode="HTML"
            )
            return

        lines = ["📦 <b>لیست آخرین سفارش‌های شما:</b>\n━━━━━━━━━━━━━━━━━━━"]
        for o in orders:
            j_date = jdatetime.datetime.fromgregorian(datetime=o.created_at).strftime("%Y/%m/%d - %H:%M")
            status_badge = OrderStatus(o.status).fa_title
            items_summary = ", ".join([f"{it.product_title} (×{it.quantity})" for it in o.items])

            lines.append(
                f"🔖 <b>شماره سفارش:</b> <code>{o.order_number}</code>\n"
                f"🗓 <b>تاریخ ثبت:</b> {j_date}\n"
                f"🛍 <b>اقلام:</b> {items_summary[:60]}\n"
                f"💰 <b>مبلغ کل:</b> <b>{o.total_amount_irr:,.0f} تومان</b>\n"
                f"🚦 <b>وضعیت:</b> {status_badge}\n"
            )
            if o.reject_reason and o.status == OrderStatus.REJECTED.value:
                lines.append(f"⚠️ <i>علت رد سفارش: {o.reject_reason}</i>\n")
            lines.append("───────────────────")

        await message.answer("\n".join(lines), parse_mode="HTML")
