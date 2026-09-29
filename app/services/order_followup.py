import logging
from typing import Optional, Tuple
from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.models.order import Order, OrderStatus
from app.models.setting import AppSetting

logger = logging.getLogger(__name__)


def format_order_followup_message(
    order: Order,
    status_val: str,
    extra_data: Optional[dict] = None
) -> Tuple[str, Optional[InlineKeyboardMarkup]]:
    """
    Constructs an informative, polite, English HTML message and inline keyboard
    for customer order lifecycle follow-up notifications.
    """
    extra = extra_data or {}
    status_str = status_val.upper() if isinstance(status_val, str) else str(status_val)

    items_list = []
    if order.items:
        for it in order.items:
            var_txt = f" ({it.variation_title})" if it.variation_title else ""
            items_list.append(f"▫️ {it.product_title}{var_txt} (×{it.quantity})")
    items_summary = "\n".join(items_list) if items_list else "Registered order items"

    currency = order.currency or "USD"
    if order.total_amount_currency:
        total_price = f"${order.total_amount_currency:,.2f} {currency}"
    else:
        total_price = f"${order.total_amount_irr:,.2f}"

    keyboard_buttons = []

    if status_str == OrderStatus.APPROVED.value:
        title = "🎉 <b>Order Approved!</b>"
        body = (
            f"Your payment has been successfully confirmed and verified. ✨\n\n"
            f"📦 <b>Status:</b> Queued for warehouse processing and packaging\n"
            f"You will receive a notification with tracking details as soon as your package ships."
        )

    elif status_str == OrderStatus.PROCESSING.value:
        title = "📦 <b>Your order is being processed</b>"
        body = (
            f"Our fulfillment team is currently collecting, inspecting, and carefully packaging your order items. ⏳\n\n"
            f"Your package will be handed over to the carrier shortly."
        )

    elif status_str == OrderStatus.SHIPPED.value:
        deliv_type = getattr(order, "delivery_type", "POST") or "POST"
        deliv_type = deliv_type.upper()

        if deliv_type == "COURIER":
            title = "🛵 <b>Your order is out for delivery!</b>"
            c_name = getattr(order, "courier_name", None)
            c_phone = getattr(order, "courier_phone", None)
            s_note = getattr(order, "shipping_note", None)
            c_info = []
            if c_name:
                c_info.append(f"👤 <b>Courier / Driver:</b> {c_name}")
            if c_phone:
                c_info.append(f"📞 <b>Contact Number:</b> <code>{c_phone}</code>")
            if s_note:
                c_info.append(f"⏱ <b>Delivery Note:</b> {s_note}")

            info_block = "\n".join(c_info) if c_info else "Package assigned to courier."
            addr_block = f"\n📍 <b>Delivery Address:</b> {order.shipping_address or '-'}"
            body = (
                f"Your package has been packed and handed to the local courier.\n\n"
                f"{info_block}"
                f"{addr_block}\n\n"
                f"Please ensure someone is available at the address. Thank you for your order! 🌹"
            )

        elif deliv_type == "IN_PERSON":
            title = "🏪 <b>Your order is ready for in-store pickup!</b>"
            p_addr = getattr(order, "pickup_address", None)
            p_hours = getattr(order, "pickup_hours", None)
            p_phone = getattr(order, "courier_phone", None)
            s_note = getattr(order, "shipping_note", None)

            p_info = []
            if p_addr:
                p_info.append(f"📍 <b>Pickup Address:</b> {p_addr}")
            if p_hours:
                p_info.append(f"🕒 <b>Pickup Hours:</b> {p_hours}")
            if p_phone:
                p_info.append(f"📞 <b>Store Phone:</b> <code>{p_phone}</code>")
            if s_note:
                p_info.append(f"📝 <b>Note:</b> {s_note}")

            info_block = "\n".join(p_info) if p_info else "Your package is ready at the store."
            body = (
                f"Your order has been packaged and is ready for pickup.\n\n"
                f"{info_block}\n\n"
                f"🔑 <b>Invoice Number for Pickup:</b> <code>{order.order_number}</code>\n"
                f"We look forward to seeing you! ✨"
            )

        else:  # POST or CARRIER
            title = "🚚 <b>Your order has been shipped!</b>"
            tr_code = getattr(order, "tracking_code", None)
            s_note = getattr(order, "shipping_note", None)

            tr_lines = []
            if tr_code:
                tr_lines.append(f"📮 <b>Tracking Number:</b>\n<code>{tr_code}</code>")
                post_url = f"https://www.17track.net/en/track?nums={tr_code}"
                tr_lines.append(f"🔗 <a href='{post_url}'>Track Package Online</a>")
                keyboard_buttons.append([
                    InlineKeyboardButton(text="🔎 Track Package Online", url=post_url)
                ])
            if s_note:
                tr_lines.append(f"📝 <b>Shipping Note:</b> {s_note}")

            tr_block = ("\n\n" + "\n".join(tr_lines)) if tr_lines else ""
            addr_block = f"\n📍 <b>Destination:</b> {order.shipping_address or '-'}"
            body = (
                f"Your package has been packaged and dispatched to the carrier."
                f"{tr_block}"
                f"{addr_block}\n\n"
                f"Thank you for shopping with us! 🌹"
            )

    elif status_str == OrderStatus.REJECTED.value:
        title = "❌ <b>Payment Verification Issue</b>"
        reason = extra.get("reason") or order.reject_reason or "Payment verification was unsuccessful."
        body = (
            f"The payment confirmation for your order could not be approved.\n\n"
            f"⚠️ <b>Reason:</b> {reason}\n\n"
            f"If you were charged or need assistance, please reply directly or contact support."
        )

    elif status_str == OrderStatus.CANCELLED.value:
        title = "🚫 <b>Your order has been cancelled</b>"
        reason = extra.get("reason") or order.reject_reason or "Order cancelled by store administration."
        body = (
            f"This order has been cancelled.\n\n"
            f"Reason: {reason}\n\n"
            f"For further questions or information, please contact support."
        )

    else:
        status_en = OrderStatus(status_str).en_title if status_str in OrderStatus._value2member_map_ else status_str
        title = f"🔔 <b>Order Status Update: {status_en}</b>"
        body = f"Your order status has been updated to <b>{status_en}</b>."

    # Build final message text
    msg = (
        f"{title}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🔖 <b>Order Number:</b> <code>{order.order_number}</code>\n"
        f"💰 <b>Total Amount:</b> {total_price}\n"
        f"🛍 <b>Items:</b>\n{items_summary}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"{body}"
    )

    # Support button if configured
    sup_user = getattr(settings, "support_chat_username", None)
    if sup_user:
        sup_user = str(sup_user).lstrip("@")
        keyboard_buttons.append([
            InlineKeyboardButton(text="💬 Customer Support", url=f"https://t.me/{sup_user}")
        ])

    kb = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons) if keyboard_buttons else None
    return msg, kb


async def send_order_followup_to_customer(
    bot: Bot,
    session: AsyncSession,
    order_id: int,
    new_status: str,
    extra_data: Optional[dict] = None
) -> bool:
    """
    Loads order with relationships, generates rich notification,
    and sends follow-up telegram message to customer.
    Safely catches any TelegramAPIError or network error.
    """
    try:
        stmt = (
            select(Order)
            .options(selectinload(Order.user), selectinload(Order.items))
            .where(Order.id == order_id)
        )
        res = await session.execute(stmt)
        order = res.scalar_one_or_none()

        if not order or not order.user or not order.user.telegram_id:
            logger.info(f"Order #{order_id} has no valid customer telegram_id to notify.")
            return False

        msg, kb = format_order_followup_message(order, new_status, extra_data)

        await bot.send_message(
            chat_id=order.user.telegram_id,
            text=msg,
            parse_mode="HTML",
            reply_markup=kb,
            disable_web_page_preview=True
        )
        logger.info(f"Sent follow-up notification to customer {order.user.telegram_id} for order #{order.order_number} ({new_status})")
        return True

    except Exception as e:
        logger.warning(f"Failed to send follow-up notification for order #{order_id} ({new_status}): {e}")
        return False
