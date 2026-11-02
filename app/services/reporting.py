import asyncio
import html
import logging
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import Dict, Tuple, Optional, Any, List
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


def format_amount(total_currency: Optional[float], total_irr: Optional[int], currency: str = "USD") -> str:
    """Format monetary amounts into clean USD/EUR display."""
    curr = (currency or "USD").upper()
    sym = "$" if curr == "USD" else ("€" if curr == "EUR" else f"{curr} ")
    if total_currency is not None and total_currency > 0:
        return f"{sym}{total_currency:,.2f}"
    if total_irr is not None and total_irr > 0:
        # Fallback to USD value if amount is in base units
        return f"{sym}{total_irr / 100.0:,.2f}" if total_irr > 1000 else f"{sym}{float(total_irr):,.2f}"
    return f"{sym}0.00"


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
            f"❌ Bot could not access chat with ID <code>{supergroup_id}</code>:\n"
            f"  ▫️ Error: <code>{e}</code>\n"
            "  ▫️ Please verify that the bot is a member of the group and SUPERGROUP_ID is correct."
        )

    if chat.type != "supergroup":
        return False, (
            f"❌ Chat type is '<code>{chat.type}</code>' (standard group), not a supergroup!\n"
            "  ▫️ Forum topics are only supported in supergroups.\n"
            "  ▫️ <b>Solution:</b> In group settings (Edit Group), enable 'Topics' to convert it into a supergroup."
        )

    if not getattr(chat, "is_forum", False):
        return False, (
            "❌ Topics feature is disabled in this group!\n"
            "  ▫️ <b>Solution:</b> Open group settings ➡️ Edit Group ➡️ Turn ON <b>Topics</b>."
        )

    try:
        bot_member = await bot.get_chat_member(supergroup_id, bot.id)
    except Exception as e:
        return False, f"❌ Failed to verify bot permissions: <code>{e}</code>"

    if bot_member.status not in ["administrator", "creator"]:
        return False, (
            f"❌ Bot is not an Administrator in this group!\n"
            f"  ▫️ Current status: <code>{bot_member.status}</code>\n"
            "  ▫️ <b>Solution:</b> Promote the bot to Administrator in group settings."
        )

    if bot_member.status == "administrator" and not getattr(
        bot_member, "can_manage_topics", False
    ):
        return False, (
            "❌ Bot is an Administrator, but lacks the 'Manage Topics' permission!\n"
            "  ▫️ <b>Solution:</b> In group settings ➡️ Administrators ➡️ Select bot ➡️ Enable <b>Manage Topics</b>."
        )

    return True, "✅ Supergroup and all required bot permissions are fully configured."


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
        conf["_errors"] = ["SUPERGROUP_ID is not configured in settings."]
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
        ("topic_orders_id", "🛒 Orders & Sales Reports", conf.get("topic_orders_id")),
        (
            "topic_receipts_id",
            "💳 Payment Receipts & Accounting",
            conf.get("topic_receipts_id"),
        ),
        (
            "topic_inventory_id",
            "⚠️ Inventory & Stock Alerts",
            conf.get("topic_inventory_id"),
        ),
        (
            "topic_active_orders_id",
            "🚚 Active Orders & Fulfillment",
            conf.get("topic_active_orders_id"),
        ),
        ("topic_backups_id", "💾 Database & System Backups", conf.get("topic_backups_id")),
        (
            "topic_users_id",
            "👤 New Users & Customer Management",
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

    date_str = (order.created_at or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M UTC")
    curr = order.currency or "USD"
    price_str = format_amount(order.total_amount_currency, order.total_amount_irr, curr)

    if order.status == OrderStatus.INQUIRY.value:
        items_text = "\n".join(
            [
                f"  ▫️ {it.display_name} × {it.quantity} (📞 Price Inquiry)"
                for it in order.items
            ]
        )
        msg = (
            f"📩 <b>New Price Inquiry Request (Catalog Mode)</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"🔖 <b>Order / Inquiry #:</b> <code>{order.order_number}</code>\n"
            f"👤 <b>Customer:</b> {order.shipping_full_name or (order.user.full_name if order.user else 'Unknown')}\n"
            f"📞 <b>Phone / Contact:</b> <code>{order.shipping_phone or (order.user.phone_number if order.user else 'N/A')}</code>\n"
            f"🆔 <b>Telegram ID:</b> <code>{order.user.telegram_id if order.user else 'N/A'}</code> (@{order.user.username if (order.user and order.user.username) else 'None'})\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"🛍 <b>Requested Items:</b>\n{items_text}\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"💰 <b>Financial Status:</b> 📞 Pending Quote\n"
            f"🗓 <b>Date:</b> {date_str}\n"
            f"🚦 <b>Status:</b> {OrderStatus(order.status).en_title}\n\n"
            f"💬 <i>You can respond with a quote from the admin panel or tickets.</i>"
        )
    else:
        items_text = "\n".join(
            [
                f"  ▫️ {it.product_title} × {it.quantity} = {format_amount(None, it.total_price_irr, curr)}"
                for it in order.items
            ]
        )
        ship_title = order.shipping_method_title or "Standard Shipping"
        ship_cost_str = (
            f" ({format_amount(None, order.shipping_cost_irr, curr)})"
            if order.shipping_cost_irr
            else " (Free)"
        )
        payment_info = (
            order.bank_card.bank_name
            if order.bank_card
            else (order.payment_account_identifier or order.payment_gateway_type or "Online Checkout")
        )
        loc_str = ""
        if order.shipping_location_url:
            loc_str = f"🗺 <b>Courier Delivery Location:</b> <a href=\"{order.shipping_location_url}\">View on Map ↗</a>\n"
        elif order.shipping_latitude is not None and order.shipping_longitude is not None:
            loc_str = f"🗺 <b>Courier Delivery Location:</b> <a href=\"https://www.google.com/maps?q={order.shipping_latitude},{order.shipping_longitude}\">View on Map ({order.shipping_latitude:.4f}, {order.shipping_longitude:.4f}) ↗</a>\n"

        msg = (
            f"📦 <b>New Order Received</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"🔖 <b>Order Number:</b> <code>{order.order_number}</code>\n"
            f"👤 <b>Customer:</b> {order.shipping_full_name or 'N/A'}\n"
            f"📞 <b>Phone:</b> <code>{order.shipping_phone or 'N/A'}</code>\n"
            f"📍 <b>Shipping Address:</b> {order.shipping_address or 'N/A'}\n"
            f"{loc_str}"
            f"📮 <b>Postal Code:</b> <code>{order.shipping_postal_code or 'N/A'}</code>\n"
            f"🚚 <b>Shipping Method:</b> <b>{ship_title}</b>{ship_cost_str}\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"🛍 <b>Order Items:</b>\n{items_text}\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"💰 <b>Total Amount:</b> <b>{price_str}</b>\n"
            f"💳 <b>Payment Account:</b> {payment_info}\n"
            f"🗓 <b>Created At:</b> {date_str}\n"
            f"🚦 <b>Status:</b> {OrderStatus(order.status).en_title}"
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
    with inline approval/rejection buttons and tags the assigned account admin.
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

    date_str = (order.created_at or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M UTC")
    customer_tag = (
        f"@{order.user.username}"
        if order.user and order.user.username
        else f"ID: {order.user.telegram_id if order.user else 'Unknown'}"
    )
    curr = order.currency or "USD"
    price_display = f"<b>{format_amount(order.total_amount_currency, order.total_amount_irr, curr)}</b>"

    ship_info = (
        f"\n🚚 <b>Shipping:</b> {order.shipping_method_title} ({format_amount(None, order.shipping_cost_irr, curr)})"
        if order.shipping_method_title
        else ""
    )

    crypto_info = ""
    if order.crypto_amount and order.crypto_amount > 0:
        crypto_info += f"\n💎 <b>Crypto Amount:</b> <b>{order.crypto_amount:,.2f} USDT</b>"
    if order.crypto_txid:
        crypto_info += f"\n🔗 <b>Transaction Hash (TXID):</b> <code>{order.crypto_txid}</code>"

    # Destination account info
    dest_info = "Default Payment Gateway"
    assigned_alert_line = ""
    if order.bank_card:
        gw_title = order.bank_card.gateway_title_fa or order.bank_card.bank_name or "Account"
        bank = order.bank_card.bank_name or ""
        owner = order.bank_card.cardholder_name or ""
        card_num = order.bank_card.card_number or ""
        mention_tag = order.bank_card.telegram_mention_tag
        is_crypto = getattr(order.bank_card, "gateway_type", "") in ["CRYPTO_WALLET", "CRYPTO_AUTOMATED", "CRYPTO"]

        if is_crypto:
            mention_row = f"\n🔹 <b>Wallet Admin:</b> {mention_tag} 🔔" if mention_tag else ""
            if mention_tag:
                assigned_alert_line = f"\n━━━━━━━━━━━━━━━━━━━\n🔔 {mention_tag} Please verify this blockchain transfer promptly."
        else:
            mention_row = f"\n🔹 <b>Account Manager:</b> {mention_tag} 🔔" if mention_tag else ""
            if mention_tag:
                assigned_alert_line = f"\n━━━━━━━━━━━━━━━━━━━\n🔔 {mention_tag} Please verify this deposit promptly."

        dest_info = (
            f"{gw_title}\n"
            f"  ▫️ Gateway/Bank: <b>{bank}</b>\n"
            f"  ▫️ Account / Address: <code>{card_num}</code>\n"
            f"  ▫️ Beneficiary: <b>{owner}</b>"
            f"{mention_row}"
        )
    elif order.payment_account_identifier:
        dest_info = f"<b>{order.payment_gateway_type or 'Account'}:</b> <code>{order.payment_account_identifier}</code>"

    caption = (
        f"🧾 <b>Payment Receipt / Verification Request</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🔖 <b>Order Number:</b> <code>{order.order_number}</code>\n"
        f"👤 <b>Customer:</b> {order.shipping_full_name or 'N/A'}\n"
        f"📞 <b>Phone:</b> <code>{order.shipping_phone or 'N/A'}</code>\n"
        f"🆔 <b>Customer Telegram:</b> {customer_tag}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"💰 <b>Total Payable:</b> {price_display}"
        f"{crypto_info}"
        f"{ship_info}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🏦 <b>Destination Account:</b>\n{dest_info}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🗓 <b>Submission Time:</b> {date_str}\n"
        f"🚦 <b>Current Status:</b> {OrderStatus(order.status).en_title}"
        f"{assigned_alert_line}"
    )

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Approve Payment",
                    callback_data=f"adm_approve:{order.id}",
                ),
                InlineKeyboardButton(
                    text="❌ Reject Payment",
                    callback_data=f"adm_reject:{order.id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🔍 View Order Details",
                    callback_data=f"adm_order_details:{order.id}",
                )
            ],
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

    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    if new_status == OrderStatus.APPROVED:
        status_stamp = f"✅ <b>Approved by {admin_name}</b>\n⏱ Time: {date_str}"
    elif new_status == OrderStatus.REJECTED:
        status_stamp = f"❌ <b>Rejected by {admin_name}</b>\nReason: {reason or 'Invalid payment proof'}\n⏱ Time: {date_str}"
    else:
        status_stamp = f"ℹ️ Status: {new_status.en_title} ({admin_name})"

    card_info = (
        f"{order.bank_card.bank_name} - {order.bank_card.cardholder_name}"
        if order.bank_card
        else (order.payment_account_identifier or "N/A")
    )
    curr = order.currency or "USD"
    price_str = format_amount(order.total_amount_currency, order.total_amount_irr, curr)

    new_caption = (
        f"💳 <b>Payment Receipt</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🔖 <b>Order Number:</b> <code>{order.order_number}</code>\n"
        f"👤 <b>Customer:</b> {order.shipping_full_name}\n"
        f"💰 <b>Amount:</b> {price_str}\n"
        f"🏦 <b>Account:</b> {card_info}\n"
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

    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    if product.stock_quantity <= 0:
        badge = "🚨 <b>Product Out of Stock! (0 units left)</b>"
        action_msg = "⚠️ This item is currently marked out of stock. Please restock immediately."
    else:
        badge = "⚠️ <b>Low Inventory Warning</b>"
        action_msg = "Please arrange restocking for this product soon."

    price_str = f"${(product.base_price_usd or 0):,.2f}" if product.base_price_usd else format_amount(None, product.current_price_irr, "USD")

    msg = (
        f"{badge}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>Product:</b> {product.title}\n"
        f"🏷 <b>Product ID:</b> <code>{product.id}</code>\n"
        f"🔢 <b>Remaining Stock:</b> <b>{product.stock_quantity} units</b>\n"
        f"📉 <b>Low Stock Threshold:</b> {product.low_stock_threshold} units\n"
        f"💰 <b>Current Price:</b> {price_str}\n"
        f"🗓 <b>Alert Timestamp:</b> {date_str}\n"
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

    total_revenue_curr = sum(o.total_amount_currency for o in approved_orders if o.total_amount_currency)
    if total_revenue_curr == 0:
        total_revenue_curr = sum(o.total_amount_irr for o in approved_orders) / 100.0 if sum(o.total_amount_irr for o in approved_orders) > 1000 else float(sum(o.total_amount_irr for o in approved_orders))

    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    msg = (
        f"📊 <b>Daily Store Sales Summary</b>\n"
        f"🗓 <b>Date:</b> {date_str} (UTC)\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>Total Orders Placed Today:</b> {total_orders}\n"
        f"✅ <b>Approved / Fulfilled Orders:</b> {len(approved_orders)}\n"
        f"⏳ <b>Pending Verification:</b> {len(pending_orders)}\n"
        f"❌ <b>Cancelled / Rejected Orders:</b> {len(rejected_orders)}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"💰 <b>Total Net Sales Today:</b>\n"
        f"<b>${total_revenue_curr:,.2f} USD</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"✨ Automated report generated by Store Bot."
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

    # Filter orders from last 30 days
    month_start = (
        datetime.now(timezone.utc)
        .replace(tzinfo=None) - timedelta(days=30)
    )

    result = await session.execute(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.created_at >= month_start)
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

    total_revenue_curr = sum(o.total_amount_currency for o in approved_orders if o.total_amount_currency)
    if total_revenue_curr == 0:
        total_revenue_curr = sum(o.total_amount_irr for o in approved_orders) / 100.0 if sum(o.total_amount_irr for o in approved_orders) > 1000 else float(sum(o.total_amount_irr for o in approved_orders))

    month_str = datetime.now(timezone.utc).strftime("%B %Y")

    msg = (
        f"📈 <b>Monthly Store Sales Performance ({month_str})</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>Total Orders (Last 30 Days):</b> {total_orders}\n"
        f"✅ <b>Approved / Fulfilled Orders:</b> {len(approved_orders)}\n"
        f"⏳ <b>Pending Verification:</b> {len(pending_orders)}\n"
        f"❌ <b>Cancelled / Rejected Orders:</b> {len(rejected_orders)}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"💰 <b>Total Net Sales:</b>\n"
        f"<b>${total_revenue_curr:,.2f} USD</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🌟 Automated monthly performance report."
    )

    await send_supergroup_message_resilient(
        bot=bot,
        chat_id=supergroup_id,
        text=msg,
        topic_id=topic_id,
        parse_mode="HTML",
    )


async def send_active_order_to_group(bot: Bot, session: AsyncSession, order_id: int):
    """
    Sends confirmed order card to the Active Orders topic with an inline button:
    [📦 Mark as Shipped (Courier Handover)].
    """
    conf = await get_supergroup_config(session)
    supergroup_id = conf["supergroup_id"]
    topic_id = conf.get("topic_active_orders_id") or conf.get("topic_orders_id")

    if not supergroup_id:
        return

    result = await session.execute(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.user), selectinload(Order.bank_card))
        .where(Order.id == order_id)
    )
    order = result.scalar_one_or_none()
    if not order:
        return

    date_str = (order.created_at or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M UTC")
    curr = order.currency or "USD"
    price_str = format_amount(order.total_amount_currency, order.total_amount_irr, curr)

    items_text = "\n".join(
        [
            f"  ▫️ <b>{it.product_title}</b> (Qty: {it.quantity})"
            for it in order.items
        ]
    )
    ship_info = (
        f"\n🚚 <b>Shipping Method:</b> {order.shipping_method_title} ({format_amount(None, order.shipping_cost_irr, curr)})"
        if order.shipping_method_title
        else ""
    )

    if order.bank_card:
        gw_text = f"{order.bank_card.bank_name or order.bank_card.gateway_type} (<code>{order.bank_card.card_number}</code>)"
    elif order.payment_account_identifier:
        gw_text = f"{order.payment_gateway_type} (<code>{order.payment_account_identifier}</code>)"
    else:
        gw_text = "Standard Checkout"

    loc_str = ""
    if order.shipping_location_url:
        loc_str = f"🗺 <b>Courier Delivery Location:</b> <a href=\"{order.shipping_location_url}\">View on Map ↗</a>\n"
    elif order.shipping_latitude is not None and order.shipping_longitude is not None:
        loc_str = f"🗺 <b>Courier Delivery Location:</b> <a href=\"https://www.google.com/maps?q={order.shipping_latitude},{order.shipping_longitude}\">View on Map ({order.shipping_latitude:.4f}, {order.shipping_longitude:.4f}) ↗</a>\n"

    msg = (
        f"🚚 <b>Order Confirmed & Ready for Fulfillment</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🔖 <b>Order Number:</b> <code>{order.order_number}</code>\n"
        f"👤 <b>Recipient:</b> {order.shipping_full_name or 'N/A'}\n"
        f"📞 <b>Phone:</b> <code>{order.shipping_phone or 'N/A'}</code>\n"
        f"📍 <b>Delivery Address:</b>\n{order.shipping_address or 'N/A'}\n"
        f"{loc_str}"
        f"📮 <b>Postal Code:</b> <code>{order.shipping_postal_code or 'N/A'}</code>"
        f"{ship_info}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>Items to Pack:</b>\n{items_text}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"💰 <b>Total Paid:</b> {price_str}\n"
        f"💳 <b>Payment Source:</b> {gw_text}\n"
        f"🗓 <b>Fulfillment Queued:</b> {date_str}\n"
        f"⏳ <b>Status:</b> Ready for carrier / courier pickup"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📦 Mark as Shipped (Courier Handover)",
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


send_active_order_card = send_active_order_to_group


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

    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    items_text = "\n".join(
        [
            f"  ▫️ <b>{it.product_title}</b> (Qty: {it.quantity})"
            for it in order.items
        ]
    )

    new_text = (
        f"🚚 <b>Order Shipped</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🔖 <b>Order Number:</b> <code>{order.order_number}</code>\n"
        f"👤 <b>Recipient:</b> {order.shipping_full_name}\n"
        f"📞 <b>Phone:</b> <code>{order.shipping_phone}</code>\n"
        f"📍 <b>Delivery Address:</b> {order.shipping_address}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"📦 <b>Shipped Items:</b>\n{items_text}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"✅ <b>Package handed over to carrier!</b>\n"
        f"👤 <b>Fulfilled by:</b> {shipped_by_name}\n"
        f"⏱ <b>Timestamp:</b> {date_str}"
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
    Includes interactive management buttons: wallet charge, customer tier, and profile info.
    """
    conf = await get_supergroup_config(session)
    supergroup_id = conf["supergroup_id"]
    topic_id = conf.get("topic_users_id") or conf.get("topic_orders_id")

    if not supergroup_id or supergroup_id == 0 or not topic_id:
        return

    cust_type = (
        "🛒 Retail Customer"
        if getattr(user, "customer_type", "RETAIL") == "RETAIL"
        else "🏢 Wholesale / Partner"
    )
    ref_info = (
        f"@{referrer.username} (ID: {referrer.telegram_id})"
        if (referrer and getattr(referrer, "username", None))
        else ("Referred" if referrer else "Direct (None)")
    )
    wallet_str = getattr(
        user,
        "formatted_wallet_balance",
        f"${getattr(user, 'wallet_balance_irr', 0) / 100.0:.2f}"
    )

    text = (
        f"👤 <b>#NewUser Registered in Bot:</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>Full Name:</b> {user.full_name or 'N/A'}\n"
        f"• <b>Username:</b> @{user.username or 'None'}\n"
        f"• <b>Telegram ID:</b> <code>{user.telegram_id}</code>\n"
        f"• <b>Customer Tier:</b> {cust_type}\n"
        f"• <b>Wallet Balance:</b> {wallet_str}\n"
        f"• <b>Referrer:</b> {ref_info}\n"
        f"• <b>Preferred Currency:</b> {user.preferred_currency or 'USD'}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"⚙️ <i>Manage this customer account with the actions below:</i>"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💰 Wallet Top-Up", callback_data=f"adm_user_wallet:{user.id}"
                ),
                InlineKeyboardButton(
                    text="👥 Toggle Tier (Retail/Wholesale)",
                    callback_data=f"adm_user_role:{user.id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🚫 Block / Unblock", callback_data=f"adm_user_toggle:{user.id}"
                ),
                InlineKeyboardButton(
                    text="📋 Profile & Orders", callback_data=f"adm_user_info:{user.id}"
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
    """Format single product details for Telegram HTML message."""
    lines: List[str] = []

    # 1. Header Line
    title_esc = html.escape(p.title)
    lines.append(f"📦 <b>{index}. {title_esc}</b> (ID: <code>{p.id}</code>)")

    # 2. Details
    details: List[str] = []

    if "sku" in selected_cols and p.sku:
        details.append(f"SKU: <code>{html.escape(p.sku)}</code>")

    if "category" in selected_cols:
        cat_name = (
            html.escape(p.category.name)
            if (p.category and p.category.name)
            else "Uncategorized"
        )
        details.append(f"Category: {cat_name}")

    if "brand" in selected_cols:
        brand_name = (
            html.escape(p.brand.name)
            if (p.brand and p.brand.name)
            else "None"
        )
        details.append(f"Brand: {brand_name}")

    if "current_price_irr" in selected_cols:
        price_val = f"${(p.base_price_usd or 0):,.2f}" if p.base_price_usd else format_amount(None, p.current_price_irr, "USD")
        details.append(f"Retail Price: <b>{price_val}</b>")

    if "base_price_usd" in selected_cols and p.base_price_usd:
        details.append(f"USD Price: ${p.base_price_usd:,.2f}")

    if "wholesale_price_irr" in selected_cols and (p.wholesale_price_irr or p.wholesale_price_usd):
        min_q = p.min_wholesale_quantity or 1
        ws_amt = f"${p.wholesale_price_usd:,.2f}" if p.wholesale_price_usd else format_amount(None, p.wholesale_price_irr, "USD")
        details.append(f"Wholesale: {ws_amt} (Min {min_q} units)")

    if "stock_quantity" in selected_cols:
        stock_val = p.total_stock if p.is_variable else (p.stock_quantity or 0)
        stock_badge = (
            f"<b>{stock_val} units</b>" if stock_val > 0 else "<b>Out of Stock ⚠️</b>"
        )
        details.append(f"Inventory: {stock_badge}")

    if "low_stock_threshold" in selected_cols and p.low_stock_threshold:
        details.append(f"Alert Threshold: {p.low_stock_threshold} units")

    if "is_active" in selected_cols:
        act_str = "Active ✅" if p.is_active else "Inactive ❌"
        details.append(f"Status: {act_str}")

    if "created_at" in selected_cols and p.created_at:
        details.append(f"Created: {p.created_at.strftime('%Y-%m-%d')}")

    if "description" in selected_cols and p.description:
        desc_clean = html.escape(p.description.strip())
        if len(desc_clean) > 90:
            desc_clean = desc_clean[:90] + "..."
        details.append(f"Description: {desc_clean}")

    for d in details:
        lines.append(f"   ▫️ {d}")

    # 3. Variations
    if p.is_variable and p.variations:
        lines.append("   ↳ <i>Variants & Models:</i>")
        for v in p.variations:
            v_title = html.escape(v.title) if v.title else f"Model {v.id}"
            v_parts = [f"• <b>{v_title}</b>"]
            if "current_price_irr" in selected_cols and v.current_price_irr is not None:
                v_parts.append(format_amount(None, v.current_price_irr, "USD"))
            if "stock_quantity" in selected_cols and v.stock_quantity is not None:
                v_parts.append(f"Stock: {v.stock_quantity}")
            if "is_active" in selected_cols:
                v_parts.append("Active" if v.is_active else "Inactive")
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
        return False, "Telegram Bot service is not available.", 0
    if not products:
        return False, "No products found to export.", 0

    conf = await get_supergroup_config(session)
    supergroup_id = conf.get("supergroup_id")
    if not supergroup_id:
        return (
            False,
            "Management SUPERGROUP_ID is not configured in settings.",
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

    # Split into message chunks under ~3300 characters for safety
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
    date_now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    for idx, chunk_items in enumerate(chunks, 1):
        header_lines = [
            f"📋 <b>Product Catalog & Inventory Report</b>"
            + (f" (Part {idx} of {total_chunks})" if total_chunks > 1 else ""),
            f"🗓 <b>Generated:</b> {date_now_str}",
        ]
        if filter_desc:
            header_lines.append(f"🔍 <b>Filter:</b> {filter_desc}")
        header_lines.append(f"📦 <b>Total Items:</b> {len(products)} products")
        header_lines.append("━━━━━━━━━━━━━━━━━━━")

        body = "\n\n".join(chunk_items)

        footer = ""
        if idx == total_chunks:
            footer_lines = ["\n━━━━━━━━━━━━━━━━━━━"]
            if admin_name:
                footer_lines.append(
                    f"👤 <b>Requested by:</b> {html.escape(admin_name)}"
                )
            footer_lines.append("🤖 <b>Store Management System</b>")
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
            "Failed to send Telegram messages. Please check bot permissions and SUPERGROUP_ID.",
            0,
        )

    return (
        True,
        f"Product catalog successfully sent in {sent_count} messages to management supergroup.",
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
    status_title = status_enum.en_title if status_enum else (order.status or "—")
    lines.append(f"🧾 <b>{index}. Order #{order.order_number}</b> ({status_title})")

    details: List[str] = []
    curr = order.currency or "USD"

    if "created_at" in selected_cols and order.created_at:
        date_str = order.created_at.strftime("%Y-%m-%d %H:%M")
        details.append(f"📅 Date: <code>{date_str}</code>")

    if "order_type" in selected_cols:
        t_str = "Wholesale" if order.is_wholesale else "Retail"
        details.append(f"🏷 Type: {t_str}")

    if "customer_name" in selected_cols:
        name = order.shipping_full_name or (
            order.user.full_name if order.user else "—"
        )
        details.append(f"👤 Customer: {html.escape(name)}")

    if "customer_phone" in selected_cols:
        phone = order.shipping_phone or (
            order.user.phone_number if order.user else "—"
        )
        details.append(f"📞 Phone: <code>{html.escape(phone)}</code>")

    if "telegram_id" in selected_cols and order.user and order.user.telegram_id:
        details.append(f"🆔 Telegram ID: <code>{order.user.telegram_id}</code>")

    if "telegram_username" in selected_cols and order.user and order.user.username:
        details.append(f"🌐 Username: @{html.escape(order.user.username)}")

    if "total_amount_irr" in selected_cols:
        amt = format_amount(order.total_amount_currency, order.total_amount_irr, curr)
        details.append(f"💰 Total Amount: <b>{amt}</b>")

    if "discount_amount" in selected_cols and order.discount_amount_irr:
        c_code = f" (Code: {order.coupon_code})" if order.coupon_code else ""
        details.append(f"🎁 Discount: {format_amount(None, order.discount_amount_irr, curr)}{c_code}")

    if "wallet_paid" in selected_cols and order.wallet_paid_amount_irr:
        details.append(f"👛 Wallet Paid: {format_amount(None, order.wallet_paid_amount_irr, curr)}")

    if "delivery_type" in selected_cols:
        delivery_names = {
            "POST": "📮 Postal Shipping",
            "COURIER": "🛵 Express Courier",
            "IN_PERSON": "🏬 In-Store Pickup",
            "CUSTOM": "📦 Custom Delivery",
        }
        del_en = delivery_names.get(
            order.delivery_type, order.delivery_type or "Postal Shipping"
        )
        details.append(f"🚚 Delivery: {del_en}")

    if "shipping_cost" in selected_cols and order.shipping_cost_irr:
        details.append(f"💵 Shipping Cost: {format_amount(None, order.shipping_cost_irr, curr)}")

    if "tracking_info" in selected_cols:
        t_info = []
        if order.tracking_code:
            t_info.append(f"Tracking: <code>{html.escape(order.tracking_code)}</code>")
        if order.courier_name:
            t_info.append(f"Carrier: {html.escape(order.courier_name)}")
        if order.courier_phone:
            t_info.append(f"Contact: <code>{html.escape(order.courier_phone)}</code>")
        if order.pickup_address:
            t_info.append(f"Pickup: {html.escape(order.pickup_address)}")
        if t_info:
            details.append(" | ".join(t_info))

    if "shipping_address" in selected_cols:
        addr = order.shipping_address or (order.user.address if order.user else "")
        if addr:
            details.append(f"📍 Address: {html.escape(addr)}")

    if "postal_code" in selected_cols:
        pcode = order.shipping_postal_code or (
            order.user.postal_code if order.user else ""
        )
        if pcode:
            details.append(f"📮 Postal Code: <code>{html.escape(pcode)}</code>")

    if "payment_method" in selected_cols and order.payment_gateway_type:
        details.append(f"💳 Payment Method: {html.escape(order.payment_gateway_type)}")

    if "bank_card" in selected_cols:
        if order.bank_card:
            details.append(
                f"🏦 Account: {order.bank_card.bank_name or ''} ({order.bank_card.card_number})"
            )
        elif order.payment_account_identifier:
            details.append(
                f"🏦 Account: {html.escape(order.payment_account_identifier)}"
            )

    if "items_summary" in selected_cols and order.items:
        item_lines = ["📦 <b>Order Items:</b>"]
        for it in order.items:
            v_title = f" ({it.variation_title})" if it.variation_title else ""
            item_price = format_amount(None, it.unit_price_irr, curr)
            item_lines.append(
                f"   • {it.quantity} × {html.escape(it.product_title)}{v_title} ({item_price})"
            )
        details.append("\n".join(item_lines))

    if "customer_notes" in selected_cols and order.customer_notes:
        details.append(f"📝 Customer Note: <i>{html.escape(order.customer_notes)}</i>")

    if "admin_notes" in selected_cols and (order.admin_notes or order.shipping_note):
        note = order.admin_notes or order.shipping_note
        details.append(f"📌 Admin Note: <i>{html.escape(note)}</i>")

    if "shipped_at" in selected_cols and order.shipped_at:
        details.append(f"🚀 Shipped At: <code>{order.shipped_at.strftime('%Y-%m-%d %H:%M')}</code>")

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
        return False, "Telegram Bot service is not available.", 0
    if not orders:
        return False, "No orders found to send.", 0

    conf = await get_supergroup_config(session)
    supergroup_id = conf.get("supergroup_id")
    if not supergroup_id:
        return (
            False,
            "Management SUPERGROUP_ID is not configured in settings.",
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
    date_now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    for idx, chunk_items in enumerate(chunks, 1):
        header_lines = [
            f"📋 <b>Orders Report</b>"
            + (f" (Part {idx} of {total_chunks})" if total_chunks > 1 else ""),
            f"🗓 <b>Generated:</b> {date_now_str}",
        ]
        if filter_desc:
            header_lines.append(f"🔍 <b>Filter:</b> {filter_desc}")
        header_lines.append(f"🧾 <b>Total Orders:</b> {len(orders)}")
        header_lines.append("━━━━━━━━━━━━━━━━━━━")

        body = "\n\n".join(chunk_items)

        footer = ""
        if idx == total_chunks:
            footer_lines = ["\n━━━━━━━━━━━━━━━━━━━"]
            if admin_name:
                footer_lines.append(
                    f"👤 <b>Requested by:</b> {html.escape(admin_name)}"
                )
            footer_lines.append("🤖 <b>Store Management System</b>")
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
            "Failed to send Telegram messages. Please check bot permissions and SUPERGROUP_ID.",
            0,
        )

    return (
        True,
        f"Orders report successfully sent in {sent_count} messages to management supergroup.",
        sent_count,
    )
