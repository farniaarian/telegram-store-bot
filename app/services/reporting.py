import asyncio
import html
import logging
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Dict, Tuple, Optional, Any, List
import jdatetime
from aiogram import Bot
from aiogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    FSInputFile,
    Message,
)
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.setting import AppSetting
from app.models.order import Order, OrderStatus
from app.models.product import Product

logger = logging.getLogger("store_bot.reporting")


async def check_supergroup_readiness(bot: Bot, supergroup_id: int) -> Tuple[bool, str]:
    """
    Checks if a supergroup exists, is properly configured as a forum,
    and whether the bot has required admin rights (including can_manage_topics).
    Returns (is_ready, detailed_message).
    """
    try:
        chat = await bot.get_chat(supergroup_id)
    except Exception as e:
        return False, (
            f"❌ ربات نتوانست به چت با شناسه <code>{supergroup_id}</code> دسترسی پیدا کند:\n"
            f"  ▫️ علت خطا: <code>{e}</code>\n"
            "  ▫️ مطمئن شوید ربات داخل گروه عضو است و شناسه گروه صحیح است."
        )

    if chat.type != "supergroup":
        return False, (
            f"❌ نوع این چت «<code>{chat.type}</code>» است (گروه معمولی) نه سوپرگروه!\n"
            "  ▫️ قابلیت ساخت تاپیک فقط در «سوپرگروه» پشتیبانی می‌شود.\n"
            "  ▫️ <b>راه حل:</b> در تنظیمات گروه (Edit Group)، گزینه Topics (موضوعات) را یک‌بار روشن کنید تا گروه به سوپرگروه تبدیل شود."
        )

    if not getattr(chat, "is_forum", False):
        return False, (
            "❌ قابلیت موضوعات (Topics) در تنظیمات گروه خاموش است!\n"
            "  ▫️ <b>راه حل:</b> روی نام گروه کلیک کنید ⬅️ Edit Group (ویرایش گروه ✏️) ⬅️ گزینه <b>Topics (موضوعات)</b> را فعال (ON) کنید."
        )

    try:
        bot_member = await bot.get_chat_member(supergroup_id, bot.id)
    except Exception as e:
        return False, f"❌ خطا در استعلام وضعیت دسترسی ربات: <code>{e}</code>"

    if bot_member.status not in ["administrator", "creator"]:
        return False, (
            f"❌ ربات در گروه مدیر (Admin) نیست!\n"
            f"  ▫️ وضعیت فعلی ربات: <code>{bot_member.status}</code> (عضو عادی)\n"
            "  ▫️ <b>راه حل:</b> ربات را در گروه به مدیر (Admin) ارتقا دهید."
        )

    if bot_member.status == "administrator" and not getattr(
        bot_member, "can_manage_topics", False
    ):
        return False, (
            "❌ ربات مدیر گروه است، اما دسترسی «مدیریت موضوعات» به آن داده نشده است!\n"
            "  ▫️ <b>راه حل:</b> در تنظیمات گروه ⬅️ مدیران (Administrators) ⬅️ روی نام ربات بزنید ⬅️ دسترسی <b>Manage Topics (مدیریت موضوعات)</b> را فعال کنید."
        )

    return True, "✅ سوپرگروه و تمام دسترسی‌های ربات کاملاً آماده است."


async def get_supergroup_config(session: AsyncSession) -> Dict[str, int]:
    """Retrieve supergroup and topic IDs from DB or settings"""

    async def _get(key: str, default: int) -> int:
        res = await session.execute(select(AppSetting).where(AppSetting.key == key))
        obj = res.scalar_one_or_none()
        try:
            return int(obj.value) if obj and obj.value else default
        except ValueError:
            return default

    return {
        "supergroup_id": await _get("supergroup_id", settings.SUPERGROUP_ID),
        "topic_orders_id": await _get("topic_orders_id", settings.TOPIC_ORDERS_ID),
        "topic_receipts_id": await _get(
            "topic_receipts_id", settings.TOPIC_RECEIPTS_ID
        ),
        "topic_inventory_id": await _get(
            "topic_inventory_id", settings.TOPIC_INVENTORY_ID
        ),
        "topic_active_orders_id": await _get(
            "topic_active_orders_id", settings.TOPIC_ACTIVE_ORDERS_ID
        ),
        "topic_backups_id": await _get("topic_backups_id", settings.TOPIC_BACKUPS_ID),
        "topic_users_id": await _get("topic_users_id", settings.TOPIC_USERS_ID),
    }


async def send_supergroup_message_resilient(
    bot: Bot,
    chat_id: int,
    text: str,
    topic_id: Optional[int] = None,
    parse_mode: str = "HTML",
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> Optional[Message]:
    """
    Sends a message to the specified chat and topic thread.
    If topic_id is missing or fails (e.g. topic deleted, thread invalid),
    automatically falls back to sending directly to the supergroup so notifications are never lost.
    """
    kwargs: Dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": parse_mode,
        "reply_markup": reply_markup,
    }
    if topic_id and topic_id != 0:
        kwargs["message_thread_id"] = topic_id
    try:
        return await bot.send_message(**kwargs)
    except Exception as e:
        err_str = str(e).lower()
        if topic_id and any(k in err_str for k in ["thread", "topic", "not found"]):
            logger.warning(
                f"Sending to topic_id={topic_id} failed ({e}). Falling back to main supergroup chat..."
            )
            kwargs.pop("message_thread_id", None)
            try:
                return await bot.send_message(**kwargs)
            except Exception as e2:
                logger.error(f"Fallback sending to supergroup {chat_id} failed: {e2}")
                return None
        logger.error(f"Failed sending message to supergroup {chat_id}: {e}")
        return None


async def send_supergroup_photo_resilient(
    bot: Bot,
    chat_id: int,
    photo: Any,
    caption: str,
    topic_id: Optional[int] = None,
    parse_mode: str = "HTML",
    reply_markup: Optional[InlineKeyboardMarkup] = None,
) -> Optional[Message]:
    """
    Sends a photo to the specified chat and topic thread.
    If topic_id is invalid, falls back to sending to the main supergroup chat.
    """
    kwargs: Dict[str, Any] = {
        "chat_id": chat_id,
        "photo": photo,
        "caption": caption,
        "parse_mode": parse_mode,
        "reply_markup": reply_markup,
    }
    if topic_id and topic_id != 0:
        kwargs["message_thread_id"] = topic_id
    try:
        return await bot.send_photo(**kwargs)
    except Exception as e:
        err_str = str(e).lower()
        if topic_id and any(k in err_str for k in ["thread", "topic", "not found"]):
            logger.warning(
                f"Sending photo to topic_id={topic_id} failed ({e}). Falling back to main supergroup chat..."
            )
            kwargs.pop("message_thread_id", None)
            try:
                return await bot.send_photo(**kwargs)
            except Exception as e2:
                logger.error(f"Fallback sending photo to supergroup {chat_id}: {e2}")
                return None
        logger.error(f"Failed sending photo to supergroup {chat_id}: {e}")
        return None


async def ensure_supergroup_topics(
    bot: Bot, session: AsyncSession, force_recreate: bool = False
) -> Dict[str, Any]:
    """
    Check if Supergroup topics exist. If not configured, auto-creates forum topics
    in the Supergroup using Telegram Bot API and saves their thread IDs in settings.
    If force_recreate is True or if existing topic IDs are invalid/deleted,
    recreates them on Telegram and updates the database.
    """
    conf = await get_supergroup_config(session)
    supergroup_id = conf["supergroup_id"]

    if not supergroup_id or supergroup_id == 0:
        logger.info("SUPERGROUP_ID is not configured yet. Skipping topic creation.")
        conf["_errors"] = ["شناسه سوپرگروه (SUPERGROUP_ID) تنظیم نشده است."]
        return conf

    # Validate supergroup and bot readiness before attempting creation
    is_ready, readiness_err = await check_supergroup_readiness(bot, supergroup_id)
    if not is_ready:
        logger.error(
            f"Cannot auto-create topics in supergroup {supergroup_id}: {readiness_err}"
        )
        conf["_errors"] = [readiness_err]
        return conf

    errors = []
    topics_to_create = [
        ("topic_orders_id", "🛒 سفارشات و گزارش‌های فروش", conf.get("topic_orders_id")),
        (
            "topic_receipts_id",
            "💳 فیش‌های واریزی و حسابداری",
            conf.get("topic_receipts_id"),
        ),
        (
            "topic_inventory_id",
            "⚠️ هشدار موجودی و انبار",
            conf.get("topic_inventory_id"),
        ),
        (
            "topic_active_orders_id",
            "🚚 سفارش‌های فعال و ارسال",
            conf.get("topic_active_orders_id"),
        ),
        ("topic_backups_id", "💾 بکاپ‌های پایگاه داده", conf.get("topic_backups_id")),
        (
            "topic_users_id",
            "👤 اعضای جدید و مدیریت کاربران",
            conf.get("topic_users_id"),
        ),
    ]

    for key, topic_name, current_val in topics_to_create:
        needs_creation = force_recreate or not current_val or current_val == 0
        if not needs_creation:
            # Test if topic actually exists on Telegram
            try:
                await bot.edit_forum_topic(chat_id=supergroup_id, message_thread_id=current_val, name=topic_name)
            except Exception as test_err:
                err_str = str(test_err).upper()
                if any(k in err_str for k in ["TOPIC_ID_INVALID", "NOT FOUND", "CHAT_NOT_FOUND"]):
                    logger.warning(
                        f"Topic '{topic_name}' (thread ID: {current_val}) is dead on Telegram: {test_err}. Recreating..."
                    )
                    needs_creation = True

        if needs_creation:
            try:
                forum_topic = await bot.create_forum_topic(
                    chat_id=supergroup_id, name=topic_name
                )
                thread_id = forum_topic.message_thread_id
                conf[key] = thread_id

                # Save in DB
                res = await session.execute(
                    select(AppSetting).where(AppSetting.key == key)
                )
                setting = res.scalar_one_or_none()
                if setting:
                    setting.value = str(thread_id)
                else:
                    session.add(
                        AppSetting(
                            key=key,
                            value=str(thread_id),
                            description=f"Topic ID for {topic_name}",
                        )
                    )
                await session.commit()

                logger.info(f"Created topic '{topic_name}' with thread ID: {thread_id}")
            except Exception as e:
                err_msg = str(e)
                logger.error(
                    f"Failed to auto-create topic '{topic_name}' in supergroup {supergroup_id}: {err_msg}"
                )
                errors.append(f"{topic_name}: {err_msg}")

    if errors:
        conf["_errors"] = errors

    return conf


async def send_new_order_alert(bot: Bot, session: AsyncSession, order_id: int):
    """Notify the Orders topic about a new placed order"""
    conf = await get_supergroup_config(session)
    supergroup_id = conf["supergroup_id"]
    topic_id = conf["topic_orders_id"]

    if not supergroup_id:
        return

    result = await session.execute(
        select(Order)
        .options(
            selectinload(Order.items),
            selectinload(Order.user),
            selectinload(Order.bank_card),
        )
        .where(Order.id == order_id)
    )
    order = result.scalar_one_or_none()
    if not order:
        return

    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")
    if order.status == OrderStatus.INQUIRY.value:
        items_text = "\n".join(
            [
                f"  ▫️ {it.display_name} × {it.quantity} (📞 استعلام قیمت)"
                for it in order.items
            ]
        )
        msg = (
            f"📩 <b>درخواست جدید استعلام قیمت کالا (حالت کاتالوگ)</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"🔖 <b>شماره پیگیری:</b> <code>{order.order_number}</code>\n"
            f"👤 <b>مشتری:</b> {order.shipping_full_name or (order.user.full_name if order.user else 'نامشخص')}\n"
            f"📞 <b>شماره تماس:</b> <code>{order.shipping_phone or (order.user.phone_number if order.user else 'نامشخص')}</code>\n"
            f"🆔 <b>شناسه عددی تلگرام:</b> <code>{order.user.telegram_id if order.user else 'نامشخص'}</code> (@{order.user.username if (order.user and order.user.username) else 'ندارد'})\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"🛍 <b>اقلام درخواستی:</b>\n{items_text}\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"💰 <b>وضعیت مالی:</b> 📞 در انتظار اعلام قیمت\n"
            f"🗓 <b>زمان ثبت:</b> {j_now}\n"
            f"🚦 <b>وضعیت:</b> {OrderStatus(order.status).fa_title}\n\n"
            f"💬 <i>جهت پاسخ و اعلام قیمت می‌توانید از بخش تیکت‌ها یا سفارشات وب‌پنل اقدام فرمایید.</i>"
        )
    else:
        items_text = "\n".join(
            [
                f"  ▫️ {it.product_title} × {it.quantity} = {it.total_price_irr:,.0f} تومان"
                for it in order.items
            ]
        )
        ship_title = order.shipping_method_title or "ارسال پستی عادی"
        ship_cost_str = (
            f" ({order.shipping_cost_irr:,.0f} تومان)"
            if order.shipping_cost_irr
            else " (رایگان)"
        )
        loc_str = ""
        if order.shipping_location_url:
            loc_str = f"🗺 <b>لوکیشن تحویل پیک:</b> <a href=\"{order.shipping_location_url}\">مشاهده روی نقشه ↗</a>\n"
        elif order.shipping_latitude is not None and order.shipping_longitude is not None:
            loc_str = f"🗺 <b>لوکیشن تحویل پیک:</b> <a href=\"https://www.google.com/maps?q={order.shipping_latitude},{order.shipping_longitude}\">مشاهده روی نقشه ({order.shipping_latitude:.4f}, {order.shipping_longitude:.4f}) ↗</a>\n"

        msg = (
            f"📦 <b>ثبت سفارش جدید</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"🔖 <b>شماره سفارش:</b> <code>{order.order_number}</code>\n"
            f"👤 <b>مشتری:</b> {order.shipping_full_name or 'نامشخص'}\n"
            f"📞 <b>شماره تماس:</b> <code>{order.shipping_phone or 'نامشخص'}</code>\n"
            f"📍 <b>آدرس:</b> {order.shipping_address or 'نامشخص'}\n"
            f"{loc_str}"
            f"📮 <b>کد پستی:</b> <code>{order.shipping_postal_code or 'نامشخص'}</code>\n"
            f"🚚 <b>روش ارسال انتخابی:</b> <b>{ship_title}</b>{ship_cost_str}\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"🛍 <b>اقلام سفارش:</b>\n{items_text}\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"💰 <b>مبلغ کل:</b> <b>{order.total_amount_irr:,.0f} تومان</b>\n"
            f"💳 <b>کارت اختصاصی:</b> {order.bank_card.bank_name if order.bank_card else 'نامشخص'} ({order.bank_card.cardholder_name if order.bank_card else ''})"
            + (
                f" [مسئول: {order.bank_card.telegram_mention_tag}]"
                if (order.bank_card and order.bank_card.telegram_mention_tag)
                else ""
            )
            + "\n"
            f"🗓 <b>زمان ثبت:</b> {j_now}\n"
            f"🚦 <b>وضعیت:</b> {OrderStatus(order.status).fa_title}"
        )

    await send_supergroup_message_resilient(
        bot=bot,
        chat_id=supergroup_id,
        text=msg,
        topic_id=topic_id,
        parse_mode="HTML",
    )


async def send_receipt_for_approval(bot: Bot, session: AsyncSession, order_id: int):
    """
    Sends the uploaded payment receipt photo to the Payment Receipts topic
    with inline approval/rejection buttons and tags the assigned card admin.
    """
    conf = await get_supergroup_config(session)
    supergroup_id = conf["supergroup_id"]
    topic_id = conf["topic_receipts_id"]

    if not supergroup_id:
        return

    result = await session.execute(
        select(Order)
        .options(selectinload(Order.user), selectinload(Order.bank_card))
        .where(Order.id == order_id)
    )
    order = result.scalar_one_or_none()
    if not order or (not order.receipt_image_url and not order.crypto_txid):
        return

    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")
    customer_tag = (
        f"@{order.user.username}"
        if order.user and order.user.username
        else f"ID: {order.user.telegram_id if order.user else 'نامشخص'}"
    )
    ship_info = (
        f"\n🚚 <b>روش ارسال:</b> {order.shipping_method_title} ({order.shipping_cost_irr:,.0f} ت)"
        if order.shipping_method_title
        else ""
    )

    # Currency format
    curr = order.currency or "IRT"
    if curr in ["USD", "EUR"]:
        sym = "$" if curr == "USD" else "€"
        price_display = f"<b>{sym}{order.total_amount_currency:,.2f} {curr}</b> ({order.total_amount_irr:,.0f} تومان معادل)"
    else:
        price_display = f"<b>{order.total_amount_irr:,.0f} تومان</b>"

    crypto_info = ""
    if order.crypto_amount and order.crypto_amount > 0:
        crypto_info += (
            f"\n💎 <b>مبلغ رمزارز:</b> <b>{order.crypto_amount:,.2f} USDT</b>"
        )
    if order.crypto_txid:
        crypto_info += f"\n🔗 <b>هش تراکنش (TXID):</b> <code>{order.crypto_txid}</code>"

    # Precise destination account info with assigned Telegram admin
    assigned_mention = ""
    assigned_alert_line = ""
    if order.bank_card:
        gw_title = order.bank_card.gateway_title_fa
        bank = order.bank_card.bank_name
        owner = order.bank_card.cardholder_name
        card_num = order.bank_card.formatted_card_number
        mention_tag = order.bank_card.telegram_mention_tag
        is_crypto = getattr(order.bank_card, "gateway_type", "") == "CRYPTO_WALLET"

        if is_crypto:
            mention_row = (
                f"\n🔹 <b>مسئول ولت:</b> {mention_tag} 🔔" if mention_tag else ""
            )
            if mention_tag:
                assigned_alert_line = f"\n━━━━━━━━━━━━━━━━━━━\n🔔 {mention_tag} لطفاً هش و واریزی به این ولت را هرچه سریع‌تر بررسی فرمایید."
        else:
            mention_row = (
                f"\n🔹 <b>مسئول کارت:</b> {mention_tag} 🔔" if mention_tag else ""
            )
            if mention_tag:
                assigned_alert_line = f"\n━━━━━━━━━━━━━━━━━━━\n🔔 {mention_tag} لطفاً فیش و واریزی به این کارت را هرچه سریع‌تر بررسی فرمایید."

        dest_card_text = (
            f"🔹 <b>درگاه:</b> {gw_title}\n"
            f"🔹 <b>بانک/شبکه:</b> {bank}\n"
            f"🔹 <b>صاحب حساب/ولت:</b> {owner}\n"
            f"🔹 <b>شماره کارت / آدرس ولت مقصد:</b>\n"
            f"<code>{card_num}</code>{mention_row}"
        )
    elif order.payment_account_identifier:
        dest_card_text = f"🔹 <b>حساب/ولت مقصد:</b> <code>{order.payment_account_identifier}</code> ({order.payment_gateway_type})"
    else:
        dest_card_text = "نامشخص"

    caption = (
        f"💳 <b>رسید پرداختی جدید برای بررسی</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🔖 <b>شماره سفارش:</b> <code>{order.order_number}</code>\n"
        f"👤 <b>مشتری:</b> {order.shipping_full_name} ({customer_tag})\n"
        f"📞 <b>شماره تماس:</b> <code>{order.shipping_phone}</code>\n"
        f"💰 <b>مبلغ فاکتور:</b> {price_display}{ship_info}{crypto_info}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🏦 <b>واریز شده به این حساب/ولت:</b>\n{dest_card_text}\n"
        f"🗓 <b>زمان ارسال رسید:</b> {j_now}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"⏳ <b>وضعیت:</b> در انتظار بررسی ادمین{assigned_alert_line}"
    )

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ تایید فیش و ثبت نهایی",
                    callback_data=f"approve_rcpt:{order.id}",
                ),
                InlineKeyboardButton(
                    text="❌ رد فیش", callback_data=f"reject_rcpt:{order.id}"
                ),
            ]
        ]
    )

    try:
        sent_msg = None
        if order.receipt_image_url or order.receipt_telegram_file_id:
            photo = None
            if order.receipt_telegram_file_id:
                photo = order.receipt_telegram_file_id
            elif order.receipt_image_url:
                file_p = Path(order.receipt_image_url)
                if not file_p.exists():
                    file_p = settings.UPLOAD_DIR / "receipts" / file_p.name
                if file_p.exists():
                    photo = FSInputFile(str(file_p))

            if photo:
                sent_msg = await send_supergroup_photo_resilient(
                    bot=bot,
                    chat_id=supergroup_id,
                    photo=photo,
                    caption=caption,
                    topic_id=topic_id,
                    parse_mode="HTML",
                    reply_markup=keyboard,
                )
            else:
                sent_msg = await send_supergroup_message_resilient(
                    bot=bot,
                    chat_id=supergroup_id,
                    text=caption,
                    topic_id=topic_id,
                    parse_mode="HTML",
                    reply_markup=keyboard,
                )
        else:
            sent_msg = await send_supergroup_message_resilient(
                bot=bot,
                chat_id=supergroup_id,
                text=caption,
                topic_id=topic_id,
                parse_mode="HTML",
                reply_markup=keyboard,
            )

        if sent_msg:
            order.supergroup_message_id = sent_msg.message_id
            await session.commit()
    except Exception as e:
        logger.error(f"Error sending receipt alert to supergroup: {e}")


async def update_receipt_status_in_group(
    bot: Bot,
    session: AsyncSession,
    order: Order,
    new_status: OrderStatus,
    admin_name: str,
    reason: str = "",
):
    """
    Updates the receipt message in the Supergroup topic:
    Edits caption to show approval/rejection badge, admin name, timestamp,
    and removes the interactive buttons.
    """
    conf = await get_supergroup_config(session)
    supergroup_id = conf["supergroup_id"]
    if not supergroup_id or not order.supergroup_message_id:
        return

    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")

    if new_status == OrderStatus.APPROVED:
        status_stamp = f"✅ <b>تایید شده توسط {admin_name}</b>\n⏱ ساعت: {j_now}"
    elif new_status == OrderStatus.REJECTED:
        status_stamp = f"❌ <b>رد شده توسط {admin_name}</b>\nعلت: {reason or 'فیش نامعتبر'}\n⏱ ساعت: {j_now}"
    else:
        status_stamp = f"ℹ️ وضعیت: {new_status.fa_title} ({admin_name})"

    card_info = (
        f"{order.bank_card.bank_name} - {order.bank_card.cardholder_name}"
        if order.bank_card
        else "نامشخص"
    )

    new_caption = (
        f"💳 <b>فیش پرداختی سفارش</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🔖 <b>شماره سفارش:</b> <code>{order.order_number}</code>\n"
        f"👤 <b>مشتری:</b> {order.shipping_full_name}\n"
        f"💰 <b>مبلغ:</b> {order.total_amount_irr:,.0f} تومان\n"
        f"🏦 <b>کارت:</b> {card_info}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"{status_stamp}"
    )

    try:
        await bot.edit_message_caption(
            chat_id=supergroup_id,
            message_id=order.supergroup_message_id,
            caption=new_caption,
            parse_mode="HTML",
            reply_markup=None,  # Remove buttons
        )
    except Exception as e:
        logger.warning(f"Failed to edit receipt message in supergroup: {e}")


async def send_low_stock_alert(bot: Bot, session: AsyncSession, product: Product):
    """Send low stock or out-of-stock alert to Inventory topic"""
    conf = await get_supergroup_config(session)
    supergroup_id = conf["supergroup_id"]
    topic_id = conf["topic_inventory_id"]

    if not supergroup_id:
        return

    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")
    if product.stock_quantity <= 0:
        badge = "🚨 <b>اتمام موجودی محصول! (موجودی صفر)</b>"
        action_msg = "⚠️ این محصول هم‌اکنون در ربات ناموجود نمایش داده می‌شود. فوراً اقدام به شارژ انبار نمایید."
    else:
        badge = "⚠️ <b>هشدار کسری موجودی انبار</b>"
        action_msg = "لطفاً نسبت به تامین و شارژ مجدد این محصول اقدام کنید."

    msg = (
        f"{badge}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>نام محصول:</b> {product.title}\n"
        f"🏷 <b>شناسه محصول:</b> <code>{product.id}</code>\n"
        f"🔢 <b>موجودی باقیمانده:</b> <b>{product.stock_quantity} عدد</b>\n"
        f"📉 <b>حداقل آستانه هشدار:</b> {product.low_stock_threshold} عدد\n"
        f"💰 <b>قیمت فعلی:</b> {product.current_price_irr:,.0f} تومان\n"
        f"🗓 <b>زمان ثبت هشدار:</b> {j_now}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"{action_msg}"
    )

    await send_supergroup_message_resilient(
        bot=bot,
        chat_id=supergroup_id,
        text=msg,
        topic_id=topic_id,
        parse_mode="HTML",
    )


async def send_daily_sales_report(bot: Bot, session: AsyncSession):
    """Generate daily sales recap and send to Orders topic"""
    conf = await get_supergroup_config(session)
    supergroup_id = conf["supergroup_id"]
    topic_id = conf["topic_orders_id"]

    if not supergroup_id:
        return

    # Filter orders from start of today UTC
    today_start = (
        datetime.now(timezone.utc)
        .replace(tzinfo=None)
        .replace(hour=0, minute=0, second=0, microsecond=0)
    )

    result = await session.execute(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.created_at >= today_start)
    )
    orders = result.scalars().all()

    total_orders = len(orders)
    approved_orders = [
        o
        for o in orders
        if o.status in [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]
    ]
    pending_orders = [
        o
        for o in orders
        if o.status
        in [OrderStatus.PENDING_PAYMENT.value, OrderStatus.PENDING_APPROVAL.value]
    ]
    rejected_orders = [o for o in orders if o.status == OrderStatus.REJECTED.value]

    total_revenue = sum(o.total_amount_irr for o in approved_orders)
    j_today = jdatetime.date.today().strftime("%Y/%m/%d")

    msg = (
        f"📊 <b>گزارش فروش روزانه فروشگاه</b>\n"
        f"🗓 <b>تاریخ:</b> {j_today}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>کل سفارش‌های ثبت‌شده امروز:</b> {total_orders} سفارش\n"
        f"✅ <b>سفارش‌های تایید شده:</b> {len(approved_orders)}\n"
        f"⏳ <b>سفارش‌های در انتظار بررسی:</b> {len(pending_orders)}\n"
        f"❌ <b>سفارش‌های رد شده / لغو:</b> {len(rejected_orders)}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"💰 <b>مجموع فروش قطعی امروز:</b>\n"
        f"<b>{total_revenue:,.0f} تومان</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"✨ گزارش به‌صورت خودکار توسط سیستم گزارش‌دهی ایجاد شد."
    )

    await send_supergroup_message_resilient(
        bot=bot,
        chat_id=supergroup_id,
        text=msg,
        topic_id=topic_id,
        parse_mode="HTML",
    )


async def send_monthly_sales_report(bot: Bot, session: AsyncSession):
    """Generate monthly sales recap and send to Orders topic"""
    conf = await get_supergroup_config(session)
    supergroup_id = conf["supergroup_id"]
    topic_id = conf["topic_orders_id"]

    if not supergroup_id:
        return

    # Last 30 days
    month_start = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=30)

    result = await session.execute(select(Order).where(Order.created_at >= month_start))
    orders = result.scalars().all()

    total_orders = len(orders)
    approved_orders = [
        o
        for o in orders
        if o.status in [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]
    ]
    total_revenue = sum(o.total_amount_irr for o in approved_orders)

    j_month = jdatetime.date.today().strftime("%B %Y")

    msg = (
        f"📈 <b>گزارش عملکرد ماهانه فروشگاه ({j_month})</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>کل سفارشات ۳۰ روز اخیر:</b> {total_orders}\n"
        f"✅ <b>سفارشات موفق:</b> {len(approved_orders)}\n"
        f"💰 <b>مجموع درآمد ۳۰ روز اخیر:</b>\n"
        f"<b>{total_revenue:,.0f} تومان</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🌟 گزارش ماهانه خودکار"
    )

    await send_supergroup_message_resilient(
        bot=bot,
        chat_id=supergroup_id,
        text=msg,
        topic_id=topic_id,
        parse_mode="HTML",
    )


async def send_active_order_card(bot: Bot, session: AsyncSession, order_id: int):
    """
    Sends an active order card to the Active Orders Topic with a button
    for group members to mark it as SHIPPED after packing/dispatching.
    """
    conf = await get_supergroup_config(session)
    supergroup_id = conf["supergroup_id"]
    topic_id = conf.get("topic_active_orders_id") or conf.get("topic_orders_id")

    if not supergroup_id:
        return

    result = await session.execute(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.user))
        .where(Order.id == order_id)
    )
    order = result.scalar_one_or_none()
    if not order:
        return

    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")
    items_text = "\n".join(
        [
            f"  ▫️ <b>{it.product_title}</b> (تعداد: {it.quantity} عدد)"
            for it in order.items
        ]
    )
    ship_info = (
        f"\n🚚 <b>روش ارسال:</b> {order.shipping_method_title} (کرایه: {order.shipping_cost_irr:,.0f} تومان)"
        if order.shipping_method_title
        else ""
    )

    if order.bank_card:
        gw_text = f"{order.bank_card.gateway_title_fa} ({order.bank_card.bank_name} - <code>{order.bank_card.formatted_card_number}</code>)"
    elif order.payment_account_identifier:
        gw_text = f"{order.payment_gateway_type} (<code>{order.payment_account_identifier}</code>)"
    else:
        gw_text = "نامشخص"

    loc_str = ""
    if order.shipping_location_url:
        loc_str = f"🗺 <b>لوکیشن تحویل پیک:</b> <a href=\"{order.shipping_location_url}\">مشاهده روی نقشه ↗</a>\n"
    elif order.shipping_latitude is not None and order.shipping_longitude is not None:
        loc_str = f"🗺 <b>لوکیشن تحویل پیک:</b> <a href=\"https://www.google.com/maps?q={order.shipping_latitude},{order.shipping_longitude}\">مشاهده روی نقشه ({order.shipping_latitude:.4f}, {order.shipping_longitude:.4f}) ↗</a>\n"

    msg = (
        f"🚚 <b>سفارش تایید شده و آماده ارسال</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🔖 <b>شماره سفارش:</b> <code>{order.order_number}</code>\n"
        f"👤 <b>تحویل‌گیرنده:</b> {order.shipping_full_name or 'نامشخص'}\n"
        f"📞 <b>شماره تماس:</b> <code>{order.shipping_phone or 'نامشخص'}</code>\n"
        f"📍 <b>آدرس مقصد:</b>\n{order.shipping_address or 'نامشخص'}\n"
        f"{loc_str}"
        f"📮 <b>کد پستی:</b> <code>{order.shipping_postal_code or 'نامشخص'}</code>"
        f"{ship_info}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>اقلام جهت بسته‌بندی:</b>\n{items_text}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"💰 <b>مبلغ کل:</b> {order.total_amount_irr:,.0f} تومان (فیش تایید شده)\n"
        f"💳 <b>واریز شده به:</b> {gw_text}\n"
        f"🗓 <b>زمان آماده‌سازی:</b> {j_now}\n"
        f"⏳ <b>وضعیت:</b> در انتظار تحویل به پست / پیک"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📦 اعلام ارسال شد (تیک تحویل به پست)",
                    callback_data=f"mark_shipped:{order.id}",
                )
            ]
        ]
    )

    sent = await send_supergroup_message_resilient(
        bot=bot,
        chat_id=supergroup_id,
        text=msg,
        topic_id=topic_id,
        parse_mode="HTML",
        reply_markup=kb,
    )
    if sent:
        order.active_orders_message_id = sent.message_id
        await session.commit()
        logger.info(
            f"Active order card #{order.id} posted to topic {topic_id} (msg_id: {sent.message_id})"
        )


async def update_active_order_shipped(
    bot: Bot, session: AsyncSession, order: Order, shipped_by_name: str
):
    """
    Updates the active order message in the topic when marked as shipped by a group member.
    """
    conf = await get_supergroup_config(session)
    supergroup_id = conf["supergroup_id"]
    if not supergroup_id or not order.active_orders_message_id:
        return

    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")
    items_text = "\n".join(
        [
            f"  ▫️ <b>{it.product_title}</b> (تعداد: {it.quantity} عدد)"
            for it in order.items
        ]
    )

    new_text = (
        f"🚚 <b>سفارش ارسال شد</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🔖 <b>شماره سفارش:</b> <code>{order.order_number}</code>\n"
        f"👤 <b>تحویل‌گیرنده:</b> {order.shipping_full_name}\n"
        f"📞 <b>شماره تماس:</b> <code>{order.shipping_phone}</code>\n"
        f"📍 <b>آدرس:</b> {order.shipping_address}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>اقلام ارسال شده:</b>\n{items_text}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"✅ <b>مرسوله تحویل پست/پیک گردید!</b>\n"
        f"👤 <b>فرستنده:</b> {shipped_by_name}\n"
        f"⏱ <b>زمان ارسال:</b> {j_now}"
    )

    try:
        await bot.edit_message_text(
            chat_id=supergroup_id,
            message_id=order.active_orders_message_id,
            text=new_text,
            parse_mode="HTML",
            reply_markup=None,  # Remove the button
        )
        logger.info(
            f"Active order card #{order.id} marked as shipped by {shipped_by_name}"
        )
    except Exception as e:
        logger.warning(f"Failed to update active order message in topic: {e}")


async def send_new_user_alert(bot: Bot, user, session: AsyncSession, referrer=None):
    """
    Send an immediate report to the dedicated Supergroup topic when a new user starts the bot.
    Includes interactive management buttons: wallet charge, customer type toggle, and details.
    """
    conf = await get_supergroup_config(session)
    supergroup_id = conf["supergroup_id"]
    topic_id = conf.get("topic_users_id") or conf.get("topic_orders_id")

    if not supergroup_id or supergroup_id == 0 or not topic_id:
        return

    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

    cust_type_fa = (
        "🛒 خریدار عادی"
        if getattr(user, "customer_type", "RETAIL") == "RETAIL"
        else "🏢 عمده‌فروش / همکار"
    )
    ref_info = (
        f"@{referrer.username} (ID: {referrer.telegram_id})"
        if (referrer and getattr(referrer, "username", None))
        else ("دارد" if referrer else "ندارد (مستقیم)")
    )
    wallet_str = getattr(
        user,
        "formatted_wallet_balance",
        f"{getattr(user, 'wallet_balance_irr', 0):,.0f} تومان",
    )

    text = (
        f"👤 <b>#عضو_جدید در ربات ثبت شد:</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>نام و مشخصات:</b> {user.full_name or 'نامشخص'}\n"
        f"• <b>نام کاربری:</b> @{user.username or 'ندارد'}\n"
        f"• <b>شناسه تلگرام:</b> <code>{user.telegram_id}</code>\n"
        f"• <b>سطح مشتری:</b> {cust_type_fa}\n"
        f"• <b>موجودی کیف پول:</b> {wallet_str}\n"
        f"• <b>معرف:</b> {ref_info}\n"
        f"• <b>ارز انتخابی:</b> {user.preferred_currency}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"⚙️ <i>از دکمه‌های زیر می‌توانید حساب این کاربر را مدیریت فرمایید:</i>"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💰 شارژ کیف پول", callback_data=f"adm_user_wallet:{user.id}"
                ),
                InlineKeyboardButton(
                    text="👥 تغییر نوع (عادی/عمده)",
                    callback_data=f"adm_user_role:{user.id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🚫 مسدود / فعال", callback_data=f"adm_user_toggle:{user.id}"
                ),
                InlineKeyboardButton(
                    text="📋 جزئیات و سفارشات", callback_data=f"adm_user_info:{user.id}"
                ),
            ],
        ]
    )

    await send_supergroup_message_resilient(
        bot=bot,
        chat_id=supergroup_id,
        text=text,
        topic_id=topic_id,
        parse_mode="HTML",
        reply_markup=kb,
    )


def format_product_telegram_block(
    p: Product,
    selected_cols: List[str],
    index: int,
) -> str:
    lines: List[str] = []

    # 1. Main Header Line
    title_str = html.escape(p.title) if p.title else f"محصول #{p.id}"
    if "id" in selected_cols and "title" in selected_cols:
        lines.append(f"🔹 <b>{index}. {title_str}</b> (کد: <code>{p.id}</code>)")
    elif "title" in selected_cols:
        lines.append(f"🔹 <b>{index}. {title_str}</b>")
    elif "id" in selected_cols:
        lines.append(f"🔹 <b>{index}. کد کالا: <code>{p.id}</code></b>")
    else:
        lines.append(f"🔹 <b>{index}. {title_str}</b>")

    # 2. Details
    details: List[str] = []

    if "category" in selected_cols:
        cat_name = (
            html.escape(p.category.name)
            if p.category and p.category.name
            else "عمومی"
        )
        details.append(f"دسته‌بندی: {cat_name}")

    if "brand" in selected_cols and p.brand:
        details.append(f"برند: {html.escape(p.brand)}")

    if "type" in selected_cols:
        t_name = "متغیر (دارای مدل)" if p.is_variable else "ساده"
        details.append(f"نوع: {t_name}")

    if "current_price_irr" in selected_cols:
        price_val = (
            f"{p.current_price_irr:,.0f} تومان"
            if p.current_price_irr
            else "۰ تومان"
        )
        details.append(f"قیمت: <b>{price_val}</b>")

    if "fixed_price_irr" in selected_cols and p.fixed_price_irr:
        details.append(f"قیمت ثابت: {p.fixed_price_irr:,.0f} تومان")

    if "base_price_usd" in selected_cols and p.base_price_usd:
        details.append(f"قیمت ارزی: ${p.base_price_usd}")

    if "custom_margin" in selected_cols and p.custom_margin_percent is not None:
        details.append(f"سود: {p.custom_margin_percent}%")

    if "custom_fee" in selected_cols and p.custom_fixed_fee:
        details.append(f"کارمزد: {p.custom_fixed_fee:,.0f} تومان")

    if "wholesale_price_irr" in selected_cols and p.wholesale_price_irr:
        min_q = p.min_wholesale_quantity or 1
        details.append(
            f"قیمت عمده: {p.wholesale_price_irr:,.0f} تومان (حداقل {min_q} عدد)"
        )

    if "wholesale_price_usd" in selected_cols and p.wholesale_price_usd:
        details.append(f"عمده ارزی: ${p.wholesale_price_usd}")

    if "stock_quantity" in selected_cols:
        stock_val = p.total_stock if p.is_variable else (p.stock_quantity or 0)
        stock_badge = (
            f"<b>{stock_val} عدد</b>" if stock_val > 0 else "<b>ناموجود ⚠️</b>"
        )
        details.append(f"موجودی: {stock_badge}")

    if "low_stock_threshold" in selected_cols and p.low_stock_threshold:
        details.append(f"آستانه کسری: {p.low_stock_threshold} عدد")

    if "is_active" in selected_cols:
        act_str = "فعال ✅" if p.is_active else "غیرفعال ❌"
        details.append(f"وضعیت: {act_str}")

    if "channel_status" in selected_cols:
        ch_str = (
            "کانال: ارسال شده" if p.is_channel_posted else "کانال: ارسال نشده"
        )
        details.append(ch_str)

    if "wc_product_id" in selected_cols and p.wc_product_id:
        details.append(f"شناسه ووکامرس: <code>{p.wc_product_id}</code>")

    if "tags" in selected_cols and p.tags:
        details.append(f"برچسب‌ها: {html.escape(p.tags)}")

    if "image_url" in selected_cols and p.image_url:
        details.append(f"لینک تصویر: {p.image_url}")

    if "created_at" in selected_cols and p.created_at:
        try:
            j_date = jdatetime.datetime.fromgregorian(
                datetime=p.created_at
            ).strftime("%Y/%m/%d")
            details.append(f"تاریخ ثبت: {j_date}")
        except Exception:
            details.append(f"تاریخ ثبت: {p.created_at.strftime('%Y/%m/%d')}")

    if "description" in selected_cols and p.description:
        desc_clean = html.escape(p.description.strip())
        if len(desc_clean) > 90:
            desc_clean = desc_clean[:90] + "..."
        details.append(f"توضیحات: {desc_clean}")

    for d in details:
        lines.append(f"   ▫️ {d}")

    # 3. Variations
    if p.is_variable and p.variations:
        lines.append("   ↳ <i>مدل‌ها و تنوع‌ها:</i>")
        for v in p.variations:
            v_title = html.escape(v.title) if v.title else f"مدل {v.id}"
            v_parts = [f"• <b>{v_title}</b>"]
            if (
                "current_price_irr" in selected_cols
                and v.current_price_irr is not None
            ):
                v_parts.append(f"{v.current_price_irr:,.0f} ت")
            if (
                "stock_quantity" in selected_cols
                and v.stock_quantity is not None
            ):
                v_parts.append(f"موجودی: {v.stock_quantity}")
            if "is_active" in selected_cols:
                v_parts.append("فعال" if v.is_active else "غیرفعال")
            if "wholesale_price_irr" in selected_cols and v.wholesale_price_irr:
                v_parts.append(f"عمده: {v.wholesale_price_irr:,.0f} ت")
            lines.append(f"     {' | '.join(v_parts)}")

    return "\n".join(lines)


async def send_product_catalog_to_supergroup(
    bot: Bot,
    session: AsyncSession,
    products: List[Product],
    selected_columns: Optional[List[str]] = None,
    filter_desc: Optional[str] = None,
    admin_name: Optional[str] = None,
) -> Tuple[bool, str, int]:
    """
    Formats the given products and their selected columns into a readable Telegram text report,
    splits into multiple sequential messages if exceeding Telegram limits, and delivers to
    the supergroup inventory topic (or fallback to main chat).
    Returns (success: bool, message: str, sent_count: int).
    """
    if not bot:
        return False, "سرویس ربات تلگرام در دسترس نیست.", 0
    if not products:
        return False, "هیچ محصولی برای ارسال یافت نشد.", 0

    conf = await get_supergroup_config(session)
    supergroup_id = conf.get("supergroup_id")
    if not supergroup_id:
        return (
            False,
            "شناسه سوپرگروه مدیریت (SUPERGROUP_ID) در تنظیمات سیستم مشخص نشده است.",
            0,
        )

    topic_id = conf.get("topic_inventory_id")

    valid_cols = (
        [c.strip() for c in selected_columns if c and c.strip()]
        if selected_columns
        else ["id", "title", "current_price_irr", "stock_quantity"]
    )
    if not valid_cols:
        valid_cols = ["id", "title", "current_price_irr", "stock_quantity"]

    product_blocks = [
        format_product_telegram_block(p, valid_cols, idx)
        for idx, p in enumerate(products, 1)
    ]

    # Split into message chunks under ~3400 characters for safety
    chunks: List[List[str]] = []
    current_chunk: List[str] = []
    current_len = 0

    for block in product_blocks:
        block_len = len(block) + 2
        if current_chunk and (current_len + block_len > 3300):
            chunks.append(current_chunk)
            current_chunk = [block]
            current_len = block_len
        else:
            current_chunk.append(block)
            current_len += block_len

    if current_chunk:
        chunks.append(current_chunk)

    total_chunks = len(chunks)
    sent_count = 0

    try:
        j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")
    except Exception:
        j_now = datetime.now().strftime("%Y/%m/%d %H:%M")

    for idx, chunk_items in enumerate(chunks, 1):
        header_lines = [
            f"📋 <b>کاتالوگ و لیست کالاها</b>"
            + (f" (بخش {idx} از {total_chunks})" if total_chunks > 1 else ""),
            f"🗓 <b>تاریخ:</b> {j_now}",
        ]
        if filter_desc:
            header_lines.append(f"🔍 <b>فیلتر:</b> {filter_desc}")
        header_lines.append(f"📦 <b>تعداد اقلام:</b> {len(products)} کالا")
        header_lines.append("━━━━━━━━━━━━━━━━━━━")

        body = "\n\n".join(chunk_items)

        footer = ""
        if idx == total_chunks:
            footer_lines = ["\n━━━━━━━━━━━━━━━━━━━"]
            if admin_name:
                footer_lines.append(
                    f"👤 <b>درخواست‌کننده:</b> {html.escape(admin_name)}"
                )
            footer_lines.append("🤖 <b>سامانه مدیریت فروشگاه</b>")
            footer = "\n".join(footer_lines)

        full_msg = "\n".join(header_lines) + "\n\n" + body + footer

        res = await send_supergroup_message_resilient(
            bot=bot,
            chat_id=supergroup_id,
            text=full_msg,
            topic_id=topic_id,
            parse_mode="HTML",
        )
        if res:
            sent_count += 1
        else:
            logger.warning(
                f"Failed to send chunk {idx}/{total_chunks} of product catalog to supergroup {supergroup_id}"
            )

        if total_chunks > 1 and idx < total_chunks:
            await asyncio.sleep(0.35)

    if sent_count == 0:
        return (
            False,
            "ارسال پیام به تلگرام ناموفق بود. دسترسی‌های ربات و شناسه گروه را بررسی فرمایید.",
            0,
        )

    return (
        True,
        f"لیست کالاها با موفقیت در {sent_count} پیام به گروه مدیریت ارسال شد.",
        sent_count,
    )


def format_order_telegram_block(
    order: Order,
    selected_cols: List[str],
    index: int,
) -> str:
    """Format single order details for Telegram HTML message."""
    lines: List[str] = []

    # 1. Header Line
    status_enum = getattr(OrderStatus, order.status, None)
    status_fa = status_enum.fa_title if status_enum else (order.status or "—")
    lines.append(f"🧾 <b>{index}. سفارش #{order.order_number}</b> ({status_fa})")

    details: List[str] = []

    if "created_at" in selected_cols and order.created_at:
        try:
            j_date = jdatetime.datetime.fromgregorian(
                datetime=order.created_at
            ).strftime("%Y/%m/%d %H:%M")
        except Exception:
            j_date = order.created_at.strftime("%Y/%m/%d %H:%M")
        details.append(f"📅 زمان ثبت: <code>{j_date}</code>")

    if "order_type" in selected_cols:
        t_str = "عمده‌فروشی" if order.is_wholesale else "تک‌فروشی"
        details.append(f"🏷 نوع سفارش: {t_str}")

    if "customer_name" in selected_cols:
        name = order.shipping_full_name or (
            order.user.full_name if order.user else "—"
        )
        details.append(f"👤 نام مشتری: {html.escape(name)}")

    if "customer_phone" in selected_cols:
        phone = order.shipping_phone or (
            order.user.phone_number if order.user else "—"
        )
        details.append(f"📞 تماس: <code>{html.escape(phone)}</code>")

    if "telegram_id" in selected_cols and order.user and order.user.telegram_id:
        details.append(f"🆔 تلگرام: <code>{order.user.telegram_id}</code>")

    if "telegram_username" in selected_cols and order.user and order.user.username:
        details.append(f"🌐 یوزرنیم: @{html.escape(order.user.username)}")

    if "total_amount_irr" in selected_cols:
        amt = (
            f"{order.total_amount_irr:,.0f} تومان"
            if order.total_amount_irr
            else "۰ تومان"
        )
        details.append(f"💰 مبلغ فاکتور: <b>{amt}</b>")

    if "discount_amount" in selected_cols and order.discount_amount_irr:
        c_code = f" (کد: {order.coupon_code})" if order.coupon_code else ""
        details.append(f"🎁 تخفیف: {order.discount_amount_irr:,.0f} تومان{c_code}")

    if "wallet_paid" in selected_cols and order.wallet_paid_amount_irr:
        details.append(f"👛 کیف‌پول: {order.wallet_paid_amount_irr:,.0f} تومان")

    if "currency" in selected_cols and order.total_amount_currency:
        details.append(
            f"💱 مبلغ ارزی: {order.total_amount_currency:.2f} {order.currency or 'IRT'}"
        )

    if "delivery_type" in selected_cols:
        delivery_names = {
            "POST": "📮 پست پیشتاز",
            "COURIER": "🛵 پیک موتوری",
            "IN_PERSON": "🏬 تحویل حضوری",
            "CUSTOM": "📦 اختصاصی",
        }
        del_fa = delivery_names.get(
            order.delivery_type, order.delivery_type or "پست پیشتاز"
        )
        details.append(f"🚚 روش ارسال: {del_fa}")

    if "shipping_cost" in selected_cols and order.shipping_cost_irr:
        details.append(f"💵 هزینه ارسال: {order.shipping_cost_irr:,.0f} تومان")

    if "tracking_info" in selected_cols:
        t_info = []
        if order.tracking_code:
            t_info.append(f"کد رهگیری: <code>{html.escape(order.tracking_code)}</code>")
        if order.courier_name:
            t_info.append(f"پیک: {html.escape(order.courier_name)}")
        if order.courier_phone:
            t_info.append(f"تماس پیک: <code>{html.escape(order.courier_phone)}</code>")
        if order.pickup_address:
            t_info.append(f"تحویل: {html.escape(order.pickup_address)}")
        if t_info:
            details.append(" | ".join(t_info))

    if "shipping_address" in selected_cols:
        addr = order.shipping_address or (order.user.address if order.user else "")
        if addr:
            details.append(f"📍 آدرس: {html.escape(addr)}")

    if "postal_code" in selected_cols:
        pcode = order.shipping_postal_code or (
            order.user.postal_code if order.user else ""
        )
        if pcode:
            details.append(f"📮 کدپستی: <code>{html.escape(pcode)}</code>")

    if "payment_method" in selected_cols and order.payment_gateway_type:
        details.append(f"💳 روش پرداخت: {html.escape(order.payment_gateway_type)}")

    if "bank_card" in selected_cols:
        if order.bank_card:
            details.append(
                f"🏦 حساب مقصد: {order.bank_card.bank_name or ''} ({order.bank_card.card_number})"
            )
        elif order.payment_account_identifier:
            details.append(
                f"🏦 حساب مقصد: {html.escape(order.payment_account_identifier)}"
            )

    if "items_summary" in selected_cols and order.items:
        item_lines = ["📦 <b>اقلام سفارش:</b>"]
        for it in order.items:
            v_title = f" ({it.variation_title})" if it.variation_title else ""
            item_lines.append(
                f"   • {it.quantity} × {html.escape(it.product_title)}{v_title} ({it.unit_price_irr:,.0f} ت)"
            )
        details.append("\n".join(item_lines))

    if "customer_notes" in selected_cols and order.customer_notes:
        details.append(f"📝 یادداشت مشتری: <i>{html.escape(order.customer_notes)}</i>")

    if "admin_notes" in selected_cols and (order.admin_notes or order.shipping_note):
        note = order.admin_notes or order.shipping_note
        details.append(f"📌 یادداشت مدیر: <i>{html.escape(note)}</i>")

    if "shipped_at" in selected_cols and order.shipped_at:
        try:
            j_shipped = jdatetime.datetime.fromgregorian(
                datetime=order.shipped_at
            ).strftime("%Y/%m/%d %H:%M")
        except Exception:
            j_shipped = order.shipped_at.strftime("%Y/%m/%d %H:%M")
        details.append(f"🚀 زمان ارسال: <code>{j_shipped}</code>")

    if details:
        lines.append("\n".join(details))

    return "\n".join(lines)


async def send_orders_to_supergroup(
    bot: Bot,
    session: AsyncSession,
    orders: List[Order],
    selected_columns: Optional[List[str]] = None,
    filter_desc: Optional[str] = None,
    admin_name: Optional[str] = None,
) -> Tuple[bool, str, int]:
    """
    Formats the given orders and their selected columns into a readable Telegram text report,
    splits into multiple sequential messages if exceeding Telegram limits, and delivers to
    the supergroup orders topic (or fallback to main chat).
    Returns (success: bool, message: str, sent_count: int).
    """
    if not bot:
        return False, "سرویس ربات تلگرام در دسترس نیست.", 0
    if not orders:
        return False, "هیچ سفارشی برای ارسال یافت نشد.", 0

    conf = await get_supergroup_config(session)
    supergroup_id = conf.get("supergroup_id")
    if not supergroup_id:
        return (
            False,
            "شناسه سوپرگروه مدیریت (SUPERGROUP_ID) در تنظیمات سیستم مشخص نشده است.",
            0,
        )

    topic_id = conf.get("topic_orders_id")

    valid_cols = (
        [c.strip() for c in selected_columns if c and c.strip()]
        if selected_columns
        else [
            "order_number",
            "created_at",
            "status",
            "customer_name",
            "customer_phone",
            "total_amount_irr",
            "delivery_type",
            "items_summary",
        ]
    )
    if not valid_cols:
        valid_cols = [
            "order_number",
            "created_at",
            "status",
            "customer_name",
            "customer_phone",
            "total_amount_irr",
            "delivery_type",
            "items_summary",
        ]

    order_blocks = [
        format_order_telegram_block(o, valid_cols, idx)
        for idx, o in enumerate(orders, 1)
    ]

    # Split into message chunks under ~3300 characters for safety
    chunks: List[List[str]] = []
    current_chunk: List[str] = []
    current_len = 0

    for block in order_blocks:
        block_len = len(block) + 2
        if current_chunk and (current_len + block_len > 3300):
            chunks.append(current_chunk)
            current_chunk = [block]
            current_len = block_len
        else:
            current_chunk.append(block)
            current_len += block_len

    if current_chunk:
        chunks.append(current_chunk)

    total_chunks = len(chunks)
    sent_count = 0

    try:
        j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")
    except Exception:
        j_now = datetime.now().strftime("%Y/%m/%d %H:%M")

    for idx, chunk_items in enumerate(chunks, 1):
        header_lines = [
            f"📋 <b>گزارش متنی سفارشات</b>"
            + (f" (بخش {idx} از {total_chunks})" if total_chunks > 1 else ""),
            f"🗓 <b>تاریخ گزارش:</b> {j_now}",
        ]
        if filter_desc:
            header_lines.append(f"🔍 <b>فیلتر:</b> {filter_desc}")
        header_lines.append(f"🧾 <b>تعداد سفارشات:</b> {len(orders)} مورد")
        header_lines.append("━━━━━━━━━━━━━━━━━━━")

        body = "\n\n".join(chunk_items)

        footer = ""
        if idx == total_chunks:
            footer_lines = ["\n━━━━━━━━━━━━━━━━━━━"]
            if admin_name:
                footer_lines.append(
                    f"👤 <b>درخواست‌کننده:</b> {html.escape(admin_name)}"
                )
            footer_lines.append("🤖 <b>سامانه مدیریت فروشگاه</b>")
            footer = "\n".join(footer_lines)

        full_msg = "\n".join(header_lines) + "\n\n" + body + footer

        res = await send_supergroup_message_resilient(
            bot=bot,
            chat_id=supergroup_id,
            text=full_msg,
            topic_id=topic_id,
            parse_mode="HTML",
        )
        if res:
            sent_count += 1
        else:
            logger.warning(
                f"Failed to send chunk {idx}/{total_chunks} of orders report to supergroup {supergroup_id}"
            )

        if total_chunks > 1 and idx < total_chunks:
            await asyncio.sleep(0.35)

    if sent_count == 0:
        return (
            False,
            "ارسال پیام به تلگرام ناموفق بود. دسترسی‌های ربات و شناسه گروه را بررسی فرمایید.",
            0,
        )

    return (
        True,
        f"گزارش سفارشات با موفقیت در {sent_count} پیام به گروه مدیریت ارسال شد.",
        sent_count,
    )


