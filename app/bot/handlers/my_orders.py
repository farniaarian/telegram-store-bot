import logging
from aiogram import Router, F
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from sqlalchemy.future import select
from sqlalchemy import desc
from sqlalchemy.orm import selectinload

from app.database import get_session_context
from app.models.user import User
from app.models.order import Order, OrderStatus
from app.models.card import BankCard
from app.bot.states import CheckoutStates
from app.services.currency import get_eur_rate, DEFAULT_EUR_USD_RATE

logger = logging.getLogger("store_bot.my_orders")
router = Router(name="my_orders_router")

@router.message(F.text.in_(["📦 Track Orders", "📦 My Orders", "Track Orders"]))
@router.callback_query(F.data == "my_orders")
async def show_my_orders(event: Message | CallbackQuery):
    """List recent orders placed by this customer with interactive actions"""
    is_cb = isinstance(event, CallbackQuery)
    user_id = event.from_user.id
    message = event.message if is_cb else event

    if is_cb:
        await event.answer()

    async with get_session_context() as session:
        user_res = await session.execute(
            select(User).where(User.telegram_id == user_id)
        )
        user = user_res.scalar_one_or_none()
        eur_rate = await get_eur_rate(session)

        if not user:
            await message.answer(
                "📦 <b>You have not placed any orders yet!</b>\n\n"
                "Once you make a purchase, you can track payment status and parcel dispatch right here.\n\n"
                "🛍 Tap «<b>🛍 Product Catalog</b>» in the menu to start shopping.",
                parse_mode="HTML"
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
                "📦 <b>You have not placed any orders yet!</b>\n\n"
                "Once you make a purchase, you can track payment status and parcel dispatch right here.\n\n"
                "🛍 Tap «<b>🛍 Product Catalog</b>» in the menu to start shopping.",
                parse_mode="HTML"
            )
            return

        await message.answer(
            f"📦 <b>Your Recent Orders ({len(orders)}):</b>\n"
            "<i>Select any order below to view details or complete pending payment.</i>",
            parse_mode="HTML"
        )

        for o in orders:
            order_date = o.created_at.strftime("%b %d, %Y - %H:%M UTC")
            status_badge = OrderStatus(o.status).en_title if o.status in OrderStatus.__members__ else o.status
            items_summary = ", ".join([f"{it.product_title} (×{it.quantity})" for it in o.items])

            total_usd = float(o.total_amount_irr or 0) / 100.0
            total_eur = total_usd * (eur_rate or DEFAULT_EUR_USD_RATE)

            card_lines = [
                f"🔖 <b>Order Ref:</b> <code>{o.order_number}</code>",
                f"🗓 <b>Date:</b> {order_date}",
                f"🛍 <b>Items:</b> {items_summary}",
                f"💰 <b>Total Amount:</b> <b>${total_usd:,.2f} USD</b> (€{total_eur:,.2f} EUR)",
                f"🚦 <b>Status:</b> {status_badge}"
            ]

            deliv_type = o.resolved_delivery_type.upper() if getattr(o, "resolved_delivery_type", None) else "POST"
            if o.status == OrderStatus.SHIPPED.value:
                if deliv_type == "COURIER":
                    card_lines.append("🛵 <b>Delivery: City Courier</b>")
                    if o.courier_name:
                        card_lines.append(f"👤 <b>Courier:</b> {o.courier_name}")
                    if o.courier_phone:
                        card_lines.append(f"📞 <b>Phone:</b> <code>{o.courier_phone}</code>")
                    if o.shipping_location_url:
                        card_lines.append(f'📍 <a href="{o.shipping_location_url}">Customer Delivery Location ↗</a>')
                    elif o.shipping_latitude is not None and o.shipping_longitude is not None:
                        card_lines.append(f'📍 <a href="https://www.google.com/maps?q={o.shipping_latitude},{o.shipping_longitude}">Delivery Location ↗</a>')
                    if o.shipping_note:
                        card_lines.append(f"📝 <b>Note:</b> {o.shipping_note}")
                elif deliv_type == "IN_PERSON":
                    card_lines.append("🏪 <b>Delivery: Store Pickup</b>")
                    if o.pickup_address:
                        card_lines.append(f"📍 <b>Address:</b> {o.pickup_address}")
                    if o.pickup_hours:
                        card_lines.append(f"🕒 <b>Hours:</b> {o.pickup_hours}")
                    if o.courier_phone:
                        card_lines.append(f"📞 <b>Contact:</b> <code>{o.courier_phone}</code>")
                    if o.shipping_note:
                        card_lines.append(f"📝 <b>Note:</b> {o.shipping_note}")
                else:
                    if o.tracking_code:
                        card_lines.append(f"📮 <b>Tracking Number:</b> <code>{o.tracking_code}</code>")
                        card_lines.append(f'🔗 <a href="https://www.17track.net/en/track?nums={o.tracking_code}">Track Package Online</a>')
                    if o.shipping_note:
                        card_lines.append(f"📝 <b>Carrier Note:</b> {o.shipping_note}")

            if o.reject_reason and o.status == OrderStatus.REJECTED.value:
                card_lines.append(f"⚠️ <i>Reason: {o.reject_reason}</i>")

            kb = None
            if o.status == OrderStatus.PENDING_PAYMENT.value:
                card_lines.append("⚠️ <i>Awaiting payment. Tap below to complete payment or submit proof:</i>")
                kb = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="💳 Submit Payment Proof 📤", callback_data=f"pay_order:{o.id}")]
                ])

            await message.answer(
                "\n".join(card_lines),
                reply_markup=kb,
                parse_mode="HTML",
                disable_web_page_preview=True
            )

@router.callback_query(F.data.startswith("pay_order:"))
async def cb_pay_order(query: CallbackQuery, state: FSMContext):
    """Initiate payment and receipt upload for a pending order"""
    order_id = int(query.data.split(":")[1])
    async with get_session_context() as session:
        o_res = await session.execute(
            select(Order).options(selectinload(Order.bank_card)).where(Order.id == order_id)
        )
        order = o_res.scalar_one_or_none()
        if not order:
            await query.answer("Order not found.", show_alert=True)
            return

        if order.status != OrderStatus.PENDING_PAYMENT.value:
            await query.answer("This order is not awaiting payment.", show_alert=True)
            return

        card = order.bank_card
        if not card:
            c_res = await session.execute(
                select(BankCard).where(BankCard.is_active.is_(True)).order_by(BankCard.usage_count.asc())
            )
            card = c_res.scalars().first()

        account_info = ""
        if card:
            account_info = (
                f"💳 <b>Payment Method:</b> {card.gateway_type}\n"
                f"👤 <b>Beneficiary / Account:</b> {card.cardholder_name}\n"
                f"🏛 <b>Account / Address:</b> <code>{card.card_number}</code>\n"
            )
            if card.iban:
                account_info += f"🔢 <b>IBAN / SWIFT:</b> <code>{card.iban}</code>\n"
            if card.instructions:
                account_info += f"ℹ️ <i>{card.instructions}</i>\n"

        total_usd = float(order.total_amount_irr or 0) / 100.0
        msg_text = (
            f"🧾 <b>Payment Instructions for Order <code>{order.order_number}</code>:</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"💰 <b>Total Payable:</b> <b>${total_usd:,.2f} USD</b>\n\n"
            f"{account_info}\n"
            "📸 <b>Please send a screenshot or photo of your payment transfer:</b>\n"
            "<i>(Upload the receipt image directly in this chat)</i>"
        )

        await query.message.answer(msg_text, parse_mode="HTML")
        await state.set_state(CheckoutStates.waiting_for_receipt_photo)
        await state.update_data(order_id=order.id, order_number=order.order_number)
        await query.answer()
