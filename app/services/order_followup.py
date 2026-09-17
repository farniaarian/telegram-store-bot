import logging
from typing import Optional, Tuple
from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.models.order import Order, OrderStatus

logger = logging.getLogger(__name__)


def format_order_followup_message(
    order: Order, status_val: str, extra_data: Optional[dict] = None
) -> Tuple[str, Optional[InlineKeyboardMarkup]]:
    """
    Constructs an informative, polite, Persian HTML message and inline keyboard
    for customer order lifecycle follow-up notifications.
    """
    extra = extra_data or {}
    status_str = status_val.upper() if isinstance(status_val, str) else str(status_val)

    items_list = []
    if order.items:
        for it in order.items:
            var_txt = f" ({it.variation_title})" if it.variation_title else ""
            items_list.append(f"▫️ {it.product_title}{var_txt} (×{it.quantity})")
    items_summary = "\n".join(items_list) if items_list else "اقلام ثبت‌شده در سفارش"

    total_price = f"{order.total_amount_irr:,.0f} تومان"
    if order.currency and order.currency != "IRT" and order.total_amount_currency:
        total_price = f"{order.total_amount_currency:,.2f} {order.currency} (معادل {order.total_amount_irr:,.0f} تومان)"

    keyboard_buttons = []

    if status_str == OrderStatus.APPROVED.value:
        title = "🎉 <b>سفارش شما تایید شد!</b>"
        body = (
            "فیش واریزی شما توسط بخش مالی تایید گردید و فاکتور نهایی شد. ✨\n\n"
            "📦 <b>وضعیت کنونی:</b> در صف پردازش و بسته‌بندی انبار\n"
            "به محض آماده‌سازی و ارسال مرسوله، مشخصات تحویل به اطلاع شما خواهد رسید."
        )

    elif status_str == OrderStatus.PROCESSING.value:
        title = "📦 <b>سفارش شما در حال پردازش و بسته‌بندی است</b>"
        body = (
            "اقلام سفارش شما توسط تیم انبارداری در حال جمع‌آوری، کنترل اصالت و بسته‌بندی نهایی است. ⏳\n\n"
            "به زودی مرسوله جهت ارسال تحویل شرکت حمل‌ونقل یا پیک خواهد شد."
        )

    elif status_str == OrderStatus.SHIPPED.value:
        deliv_type = getattr(order, "delivery_type", "POST") or "POST"
        deliv_type = deliv_type.upper()

        if deliv_type == "COURIER":
            title = "🛵 <b>سفارش شما تحویل پیک موتوری شد!</b>"
            c_name = getattr(order, "courier_name", None)
            c_phone = getattr(order, "courier_phone", None)
            s_note = getattr(order, "shipping_note", None)
            c_info = []
            if c_name:
                c_info.append(f"👤 <b>سفیر / پیک:</b> {c_name}")
            if c_phone:
                c_info.append(
                    f"📞 <b>شماره تماس راننده پیک:</b> <code>{c_phone}</code>"
                )
            if s_note:
                c_info.append(f"⏱ <b>توضیحات و هماهنگی:</b> {s_note}")

            info_block = "\n".join(c_info) if c_info else "مرسوله تحویل پیک گردید."
            addr_block = f"\n📍 <b>آدرس تحویل:</b> {order.shipping_address or '-'}"
            body = (
                f"سفارش شما بسته‌بندی شده و جهت تحویل سریع به سفیر پیک موتوری تحویل داده شد.\n\n"
                f"{info_block}"
                f"{addr_block}\n\n"
                f"لطفاً در زمان تحویل در دسترس باشید. با تشکر از خرید شما! 🌹"
            )

        elif deliv_type == "IN_PERSON":
            title = "🏪 <b>سفارش شما آماده تحویل حضوری است!</b>"
            p_addr = getattr(order, "pickup_address", None)
            p_hours = getattr(order, "pickup_hours", None)
            p_phone = getattr(order, "courier_phone", None)
            s_note = getattr(order, "shipping_note", None)

            p_info = []
            if p_addr:
                p_info.append(f"📍 <b>آدرس تحویل حضوری:</b> {p_addr}")
            if p_hours:
                p_info.append(f"🕒 <b>ساعات مراجعه:</b> {p_hours}")
            if p_phone:
                p_info.append(f"📞 <b>تلفن هماهنگی تحویل:</b> <code>{p_phone}</code>")
            if s_note:
                p_info.append(f"📝 <b>یادداشت مراجعه:</b> {s_note}")

            info_block = (
                "\n".join(p_info) if p_info else "بسته شما در فروشگاه آماده تحویل است."
            )
            body = (
                f"بسته سفارش شما بسته‌بندی شده و آماده تحویل به شما می‌باشد.\n\n"
                f"{info_block}\n\n"
                f"🔑 <b>شماره فاکتور جهت ارائه در محل:</b> <code>{order.order_number}</code>\n"
                f"منتظر دیدار شما هستیم! ✨"
            )

        else:  # POST or CUSTOM
            title = "🚚 <b>سفارش شما تحویل اداره پست / تیپاکس شد!</b>"
            tr_code = getattr(order, "tracking_code", None)
            s_note = getattr(order, "shipping_note", None)

            tr_lines = []
            if tr_code:
                tr_lines.append(
                    f"📮 <b>کد رهگیری پستی (۲۴ رقمی):</b>\n<code>{tr_code}</code>"
                )
                post_url = f"https://tracking.post.ir/?id={tr_code}"
                tr_lines.append(
                    f"🔗 <a href='{post_url}'>کلیک جهت رهگیری در سامانه شرکت ملی پست</a>"
                )
                keyboard_buttons.append(
                    [
                        InlineKeyboardButton(
                            text="🔎 سامانه آنلاین رهگیری پست", url=post_url
                        )
                    ]
                )
            if s_note:
                tr_lines.append(f"📝 <b>توضیحات ارسال:</b> {s_note}")

            tr_block = ("\n\n" + "\n".join(tr_lines)) if tr_lines else ""
            addr_block = f"\n📍 <b>آدرس مقصد:</b> {order.shipping_address or '-'}"
            body = (
                f"مرسوله شما بسته‌بندی شده و به شرکت پست / تیپاکس تحویل داده شد."
                f"{tr_block}"
                f"{addr_block}\n\n"
                f"با تشکر از اعتماد و خرید شما! 🌹"
            )

    elif status_str == OrderStatus.REJECTED.value:
        title = "❌ <b>عدم تایید فیش / سفارش</b>"
        reason = (
            extra.get("reason")
            or order.reject_reason
            or "فیش واریزی مورد تایید قرار نگرفت."
        )
        body = (
            f"فیش واریزی ارسال‌شده برای سفارش شما تایید نگردید.\n\n"
            f"⚠️ <b>علت:</b> {reason}\n\n"
            f"در صورتی که مبلغ از حسابتان کسر شده یا نیاز به ارسال مجدد فیش دارید، لطفاً از طریق بخش پیگیری سفارشات یا پشتیبانی در ارتباط باشید."
        )

    elif status_str == OrderStatus.CANCELLED.value:
        title = "🚫 <b>سفارش شما لغو شد</b>"
        reason = (
            extra.get("reason")
            or order.reject_reason
            or "سفارش توسط مدیریت یا عدم واریز لغو گردید."
        )
        body = (
            f"این سفارش لغو شده است.\n\n"
            f"علت: {reason}\n\n"
            f"جهت کسب اطلاعات بیشتر می‌توانید با پشتیبانی هماهنگ فرمایید."
        )

    else:
        status_fa = (
            OrderStatus(status_str).fa_title
            if status_str in OrderStatus.__members__
            else status_str
        )
        title = f"🔔 <b>بروزرسانی وضعیت سفارش: {status_fa}</b>"
        body = f"وضعیت سفارش شما به <b>{status_fa}</b> تغییر یافت."

    # Build final message text
    msg = (
        f"{title}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🔖 <b>شماره سفارش:</b> <code>{order.order_number}</code>\n"
        f"💰 <b>مبلغ کل:</b> {total_price}\n"
        f"🛍 <b>اقلام سفارش:</b>\n{items_summary}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"{body}"
    )

    # Support button if configured
    sup_user = getattr(settings, "support_chat_username", None)
    if sup_user:
        sup_user = str(sup_user).lstrip("@")
        keyboard_buttons.append(
            [
                InlineKeyboardButton(
                    text="💬 ارتباط با پشتیبانی", url=f"https://t.me/{sup_user}"
                )
            ]
        )

    kb = (
        InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
        if keyboard_buttons
        else None
    )
    return msg, kb


async def send_order_followup_to_customer(
    bot: Bot,
    session: AsyncSession,
    order_id: int,
    new_status: str,
    extra_data: Optional[dict] = None,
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
            logger.info(
                f"Order #{order_id} has no valid customer telegram_id to notify."
            )
            return False

        msg, kb = format_order_followup_message(order, new_status, extra_data)

        await bot.send_message(
            chat_id=order.user.telegram_id,
            text=msg,
            parse_mode="HTML",
            reply_markup=kb,
            disable_web_page_preview=True,
        )
        logger.info(
            f"Sent follow-up notification to customer {order.user.telegram_id} for order #{order.order_number} ({new_status})"
        )
        return True

    except Exception as e:
        logger.warning(
            f"Failed to send follow-up notification for order #{order_id} ({new_status}): {e}"
        )
        return False
