import logging
from aiogram import Router, F
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from aiogram.fsm.context import FSMContext
from sqlalchemy.future import select
from sqlalchemy import desc
from sqlalchemy.orm import selectinload
import jdatetime

from app.database import get_session_context
from app.models.user import User
from app.models.order import Order, OrderStatus
from app.models.card import BankCard
from app.bot.states import CheckoutStates

logger = logging.getLogger("store_bot.my_orders")
router = Router(name="my_orders_router")


@router.message(
    F.text.in_(
        ["📦 پیگیری سفارش‌ها", "📦 پیگیری سفارش‌های من", "پیگیری سفارش", "پیگیری سفارشات"]
    )
)
@router.callback_query(F.data == "my_orders")
async def show_my_orders(event: Message | CallbackQuery):
    """List recent orders placed by this customer with interactive actions"""
    message = event if isinstance(event, Message) else event.message
    user_tg_id = event.from_user.id
    if isinstance(event, CallbackQuery):
        await event.answer()
    async with get_session_context() as session:
        user_res = await session.execute(
            select(User).where(User.telegram_id == user_tg_id)
        )
        user = user_res.scalar_one_or_none()
        if not user:
            await message.answer(
                "📦 <b>شما هنوز هیچ سفارشی در فروشگاه ثبت نکرده‌اید!</b>\n\n"
                "پس از ثبت اولین خرید، می‌توانید وضعیت پرداخت و ارسال مرسوله خود را در اینجا پیگیری کنید.\n\n"
                "🛍 برای شروع خرید، از دکمه «<b>🛍 کاتالوگ محصولات</b>» استفاده فرمایید.",
                parse_mode="HTML",
            )
            return

        orders_res = await session.execute(
            select(Order)
            .options(selectinload(Order.items))
            .where(Order.user_id == user.id)
            .order_by(desc(Order.created_at))
            .limit(6)
        )
        orders = orders_res.scalars().all()

        if not orders:
            await message.answer(
                "📦 <b>شما هنوز هیچ سفارشی در فروشگاه ثبت نکرده‌اید!</b>\n\n"
                "پس از ثبت اولین خرید، می‌توانید وضعیت پرداخت و ارسال مرسوله خود را در اینجا پیگیری کنید.\n\n"
                "🛍 برای شروع خرید، از دکمه «<b>🛍 کاتالوگ محصولات</b>» استفاده فرمایید.",
                parse_mode="HTML",
            )
            return

        await message.answer(
            f"📦 <b>لیست {len(orders)} سفارش اخیر شما:</b>\n"
            f"<i>برای سفارش‌های در انتظار پرداخت، می‌توانید مستقیماً فیش واریزی خود را ارسال فرمایید.</i>",
            parse_mode="HTML",
        )

        for o in orders:
            j_date = jdatetime.datetime.fromgregorian(datetime=o.created_at).strftime(
                "%Y/%m/%d - %H:%M"
            )
            status_badge = (
                OrderStatus(o.status).fa_title
                if o.status in OrderStatus.__members__
                else o.status
            )
            items_summary = ", ".join(
                [f"{it.product_title} (×{it.quantity})" for it in o.items]
            )

            card_lines = [
                f"🔖 <b>شماره سفارش:</b> <code>{o.order_number}</code>",
                f"🗓 <b>تاریخ ثبت:</b> {j_date}",
                f"🛍 <b>اقلام:</b> {items_summary}",
                f"💰 <b>مبلغ نهایی:</b> <b>{o.total_amount_irr:,.0f} تومان</b>",
                f"🚦 <b>وضعیت:</b> {status_badge}",
            ]

            if o.shipping_method_title:
                ship_cost_str = (
                    f" ({o.shipping_cost_irr:,.0f} تومان)"
                    if o.shipping_cost_irr
                    else ""
                )
                card_lines.append(
                    f"🚚 <b>روش ارسال انتخابی:</b> {o.shipping_method_title}{ship_cost_str}"
                )

            deliv_type = o.resolved_delivery_type.upper()

            if o.status == OrderStatus.SHIPPED.value:
                if deliv_type == "COURIER":
                    card_lines.append("🛵 <b>روش ارسال: پیک موتوری</b>")
                    if o.courier_name:
                        card_lines.append(f"👤 <b>پیک / سفیر:</b> {o.courier_name}")
                    if o.courier_phone:
                        card_lines.append(
                            f"📞 <b>تلفن تماس راننده:</b> <code>{o.courier_phone}</code>"
                        )
                    if o.shipping_location_url:
                        card_lines.append(f'📍 <a href="{o.shipping_location_url}">لوکیشن ثبت‌شده شما ↗</a>')
                    elif o.shipping_latitude is not None and o.shipping_longitude is not None:
                        card_lines.append(f'📍 <a href="https://www.google.com/maps?q={o.shipping_latitude},{o.shipping_longitude}">لوکیشن ثبت‌شده شما ↗</a>')
                    if o.shipping_note:
                        card_lines.append(f"⏱ <b>توضیحات:</b> {o.shipping_note}")
                elif deliv_type == "IN_PERSON":
                    card_lines.append("🏪 <b>روش تحویل: مراجعه حضوری</b>")
                    if o.pickup_address:
                        card_lines.append(f"📍 <b>آدرس:</b> {o.pickup_address}")
                    if o.pickup_hours:
                        card_lines.append(f"🕒 <b>ساعات مراجعه:</b> {o.pickup_hours}")
                    if o.courier_phone:
                        card_lines.append(
                            f"📞 <b>تلفن هماهنگی:</b> <code>{o.courier_phone}</code>"
                        )
                    if o.shipping_note:
                        card_lines.append(f"📝 <b>توضیحات:</b> {o.shipping_note}")
                else:
                    if o.tracking_code:
                        card_lines.append(
                            f"📮 <b>کد رهگیری پستی:</b> <code>{o.tracking_code}</code>"
                        )
                        card_lines.append(
                            f'🔗 <a href="https://tracking.post.ir/?id={o.tracking_code}">رهگیری آنلاین مرسوله در سامانه پست</a>'
                        )
                    if o.shipping_note:
                        card_lines.append(f"📝 <b>توضیحات ارسال:</b> {o.shipping_note}")

            if o.reject_reason and o.status == OrderStatus.REJECTED.value:
                card_lines.append(f"⚠️ <i>علت رد فیش: {o.reject_reason}</i>")

            kb = None
            if o.status == OrderStatus.PENDING_PAYMENT.value:
                card_lines.append(
                    "⚠️ <i>این سفارش در انتظار پرداخت است. جهت تکمیل سفارش دکمه زیر را لمس کنید:</i>"
                )
                kb = InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            InlineKeyboardButton(
                                text="💳 پرداخت و ارسال فیش واریزی 📤",
                                callback_data=f"pay_order:{o.id}",
                            )
                        ]
                    ]
                )

            await message.answer(
                "\n".join(card_lines),
                reply_markup=kb,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )


@router.callback_query(F.data.startswith("pay_order:"))
async def cb_pay_order(query: CallbackQuery, state: FSMContext):
    """Initiate payment and receipt upload for a pending order"""
    order_id = int(query.data.split(":")[1])
    async with get_session_context() as session:
        o_res = await session.execute(
            select(Order)
            .options(selectinload(Order.bank_card))
            .where(Order.id == order_id)
        )
        order = o_res.scalar_one_or_none()
        if not order:
            await query.answer("سفارش یافت نشد!", show_alert=True)
            return

        if order.status != OrderStatus.PENDING_PAYMENT.value:
            await query.answer("این سفارش در انتظار پرداخت نمی‌باشد.", show_alert=True)
            return

        # Find assigned bank card or default active card
        card = order.bank_card
        if not card:
            c_res = await session.execute(
                select(BankCard)
                .where(BankCard.is_active.is_(True))
                .order_by(BankCard.usage_count.asc())
            )
            card = c_res.scalars().first()

        card_info = ""
        if card:
            card_info = (
                f"💳 <b>شماره کارت بانکی:</b>\n<code>{card.formatted_card_number}</code>\n"
                f"👤 <b>نام صاحب حساب:</b> {card.cardholder_name}\n"
                f"🏦 <b>بانک عامل:</b> {card.bank_name}\n"
            )
            if card.iban:
                card_info += f"🔢 <b>شماره شبا:</b> <code>{card.iban}</code>\n"
            if card.instructions:
                card_info += f"ℹ️ <i>{card.instructions}</i>\n"

        msg_text = (
            f"🧾 <b>اطلاعات پرداخت سفارش شماره <code>{order.order_number}</code>:</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"💰 <b>مبلغ قابل پرداخت:</b> <b>{order.total_amount_irr:,.0f} تومان</b>\n\n"
            f"{card_info}\n"
            f"📸 <b>لطفاً تصویر فیش واریزی یا اسکرین‌شات رسید تراکنش خود را ارسال فرمایید:</b>\n"
            f"<i>(عکس یا فایل تصویری رسید را در همین گفتگو ارسال نمایید)</i>"
        )

        await query.message.answer(msg_text, parse_mode="HTML")
        await state.set_state(CheckoutStates.waiting_for_receipt_photo)
        await state.update_data(order_id=order.id)
        await query.answer()
