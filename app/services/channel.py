import re
import os
import html
import logging
import asyncio
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional, Dict, Any, Tuple
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile
from aiogram.exceptions import TelegramBadRequest

from app.config import settings
from app.models.product import Product
from app.services.currency import get_setting_value, set_setting_value

logger = logging.getLogger("store_bot.channel")


def clean_hashtag(text: Optional[str]) -> str:
    """
    Format a category name, brand, or tag into a clean, valid Telegram hashtag.
    Example: 'غذای سگ و گربه' -> '#غذای_سگ_و_گربه'
             'Royal Canin' -> '#Royal_Canin'
    """
    if not text:
        return ""

    # Strip whitespace
    clean = text.strip()
    if not clean:
        return ""

    # Replace spaces, hyphens, slashes, and dots with underscores
    clean = re.sub(r"[\s\-\/\.\(\)\[\]\{\}\:\,]+", "_", clean)
    # Remove unwanted punctuation
    clean = re.sub(r"[\#\!\@\$\%\^\&\*\+\=\?\"\'\;\<\>\~]+", "", clean)
    # Collapse multiple underscores
    clean = re.sub(r"_+", "_", clean).strip("_")

    if not clean:
        return ""
    return f"#{clean}"


def clean_caption_text(html_text: Optional[str], max_length: int = 500) -> str:
    """
    Sanitize product description into plain text suitable for Telegram caption.
    Converts line breaks, strips other HTML tags, and truncates neatly.
    """
    if not html_text:
        return ""

    # Replace <br> and </p> with newlines
    text = re.sub(r"<br\s*[\/]?>", "\n", html_text, flags=re.IGNORECASE)
    text = re.sub(r"<\/p>", "\n\n", text, flags=re.IGNORECASE)
    # Strip all remaining HTML tags
    text = re.sub(r"<[^>]+>", "", text)
    # Replace multiple empty lines
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    if len(text) > max_length:
        # Truncate to nearest space
        truncated = text[:max_length]
        last_space = truncated.rfind(" ")
        if last_space > 0:
            text = truncated[:last_space] + "..."
        else:
            text = truncated + "..."
    return text


async def get_channel_config(session: AsyncSession) -> Dict[str, Any]:
    """Retrieve Telegram Channel publishing configuration from AppSetting."""
    channel_id = await get_setting_value(session, "telegram_channel_id", "")
    auto_post = await get_setting_value(session, "telegram_channel_auto_post", "false")
    bot_username = await get_setting_value(session, "telegram_channel_bot_username", "")
    app_short_name = await get_setting_value(
        session, "telegram_channel_app_short_name", "app"
    )

    return {
        "channel_id": channel_id.strip(),
        "auto_post": auto_post.lower() == "true",
        "bot_username": bot_username.strip().lstrip("@"),
        "app_short_name": app_short_name.strip() or "app",
    }


async def set_channel_config(
    session: AsyncSession,
    channel_id: str,
    auto_post: bool,
    bot_username: str = "",
    app_short_name: str = "app",
):
    """Save Telegram Channel configuration into AppSetting."""
    await set_setting_value(
        session,
        "telegram_channel_id",
        channel_id.strip(),
        "Telegram Channel ID or @Username",
    )
    await set_setting_value(
        session,
        "telegram_channel_auto_post",
        "true" if auto_post else "false",
        "Auto-post new products to channel",
    )
    if bot_username is not None:
        await set_setting_value(
            session,
            "telegram_channel_bot_username",
            bot_username.strip().lstrip("@"),
            "Bot Username for channel deep links",
        )
    if app_short_name is not None:
        await set_setting_value(
            session,
            "telegram_channel_app_short_name",
            app_short_name.strip() or "app",
            "Telegram Mini App short name",
        )


def format_channel_product_post(
    product: Product,
    bot_username: str = "",
    app_short_name: str = "app",
    webapp_url: str = "",
) -> Tuple[str, InlineKeyboardMarkup, str]:
    """
    Format a complete Telegram Channel product announcement post:
    - Bold Title
    - Clean description
    - Hashtags for Brand, Category, and Tags
    - Direct Mini App deep link
    - STRICTLY NO PRICE (as requested)
    """
    # 1. Title
    brand_icon = getattr(settings, "STORE_BRAND_ICON", "🛍️") or "🛍️"
    safe_title = html.escape(product.title or "")
    title = f"{brand_icon} <b>{safe_title}</b>"

    # 2. Description
    desc_clean = clean_caption_text(product.description or "", max_length=420)

    # 3. Hashtags
    hashtags_list = []

    # Category hashtag
    cat_name = product.category.name if product.category else None
    if cat_name:
        cat_tag = clean_hashtag(cat_name)
        if cat_tag:
            hashtags_list.append(
                f"📁 <b>دسته‌بندی:</b> #{clean_hashtag('دسته_' + cat_name).lstrip('#')}"
            )

    # Brand hashtag
    if product.brand and product.brand.strip():
        brand_clean = product.brand.strip()
        hashtags_list.append(
            f"🏷️ <b>برند:</b> #{clean_hashtag('برند_' + brand_clean).lstrip('#')}"
        )

    # Tags hashtags
    if product.tags and product.tags.strip():
        raw_tags = [t.strip() for t in re.split(r"[,،\s]+", product.tags) if t.strip()]
        tag_hashtags = [clean_hashtag(t) for t in raw_tags if clean_hashtag(t)]
        if tag_hashtags:
            hashtags_list.append(f"🔖 <b>برچسب‌ها:</b> {' '.join(tag_hashtags[:8])}")

    meta_section = "\n".join(hashtags_list)

    # 4. Generate direct Mini App deep link
    # Prefer telegram direct mini app link: https://t.me/<bot_username>/<app_short_name>?startapp=prod_<id>
    # Fallback to telegram bot start deep link: https://t.me/<bot_username>?start=prod_<id>
    # Fallback to web link: <clean_webapp_url>?prod=<id>
    if bot_username and app_short_name:
        mini_app_url = (
            f"https://t.me/{bot_username}/{app_short_name}?startapp=prod_{product.id}"
        )
    elif bot_username:
        mini_app_url = f"https://t.me/{bot_username}?start=prod_{product.id}"
    else:
        base_url = (webapp_url or settings.clean_webapp_url).rstrip("/")
        mini_app_url = f"{base_url}?prod={product.id}"

    # 5. Build caption text (STRICTLY WITHOUT PRICE)
    caption_parts = [title, "━━━━━━━━━━━━━━━━━━━"]
    if desc_clean:
        caption_parts.append(desc_clean)
        caption_parts.append("")

    if meta_section:
        caption_parts.append(meta_section)
        caption_parts.append("━━━━━━━━━━━━━━━━━━━")

    caption_parts.append("🛍️ <b>ثبت سفارش و خرید آنلاین:</b>")
    caption_parts.append(
        f'👇 جهت مشاهده و ثبت سفارش مستقیم در مینی‌اپ کلیک کنید:\n🔗 <a href="{mini_app_url}">ورود به مینی‌اپ فروشگاه</a>'
    )

    caption = "\n".join(caption_parts)

    # 6. Inline keyboard with direct WebApp button
    inline_buttons = [
        [InlineKeyboardButton(text="🛍️ ثبت سفارش در مینی‌اپ", url=mini_app_url)]
    ]
    if bot_username:
        inline_buttons.append(
            [
                InlineKeyboardButton(
                    text="🤖 ورود به ربات فروشگاه", url=f"https://t.me/{bot_username}"
                )
            ]
        )

    keyboard = InlineKeyboardMarkup(inline_keyboard=inline_buttons)
    return caption, keyboard, mini_app_url


async def test_channel_access(bot: Bot, channel_id: str) -> Dict[str, Any]:
    """
    Test whether the bot has access to the specified Telegram channel
    and possesses administrator rights to post messages.
    """
    clean_target = channel_id.strip()
    if not clean_target:
        return {"success": False, "error": "شناسه یا یوزرنیم کانال خالی است."}

    # Normalize @username or numeric chat_id
    if (
        not clean_target.startswith("@")
        and not clean_target.startswith("-100")
        and not clean_target.startswith("-")
    ):
        clean_target = f"@{clean_target}"

    try:
        chat = await bot.get_chat(chat_id=clean_target)
        bot_info = await bot.get_me()
        member = await bot.get_chat_member(chat_id=clean_target, user_id=bot_info.id)

        can_post = getattr(
            member, "can_post_messages", True
        )  # In channels or supergroups
        is_admin = member.status in ["administrator", "creator"]

        return {
            "success": True,
            "channel_title": chat.title,
            "channel_username": chat.username or "-",
            "chat_id": chat.id,
            "bot_status": member.status,
            "is_admin": is_admin,
            "can_post": can_post,
        }
    except Exception as e:
        logger.warning(f"Error testing channel access for {clean_target}: {e}")
        return {
            "success": False,
            "error": f"خطا در برقراری ارتباط با کانال ({clean_target}): {str(e)}",
        }


async def send_product_to_channel(
    bot: Bot, session: AsyncSession, product_id: int
) -> Dict[str, Any]:
    """
    Publish an individual product to the configured Telegram channel.
    Sends photo if available, otherwise formatted text.
    """
    conf = await get_channel_config(session)
    channel_id = conf["channel_id"]
    if not channel_id:
        return {"success": False, "error": "کانال تلگرام در تنظیمات مشخص نشده است."}

    # Normalize channel ID
    if not channel_id.startswith("@") and not channel_id.startswith("-"):
        channel_id = f"@{channel_id}"

    # Fetch product with category
    res = await session.execute(
        select(Product)
        .options(selectinload(Product.category), selectinload(Product.variations))
        .where(Product.id == product_id)
    )
    product = res.scalar_one_or_none()
    if not product:
        return {"success": False, "error": "محصول مورد نظر یافت نشد."}

    # Auto-resolve bot username if missing
    bot_user = conf["bot_username"]
    if not bot_user:
        try:
            bot_info = await bot.get_me()
            bot_user = bot_info.username or ""
        except Exception:
            bot_user = ""

    caption, keyboard, mini_app_url = format_channel_product_post(
        product=product,
        bot_username=bot_user,
        app_short_name=conf["app_short_name"],
        webapp_url=settings.clean_webapp_url,
    )

    try:
        # Check if product has an image
        photo_target = None
        if product.image_url:
            raw_img = product.image_url.strip()
            if raw_img.startswith("http://") or raw_img.startswith("https://"):
                photo_target = raw_img
            else:
                # Check local filesystem
                filename = os.path.basename(raw_img)
                local_path = settings.UPLOAD_DIR / "products" / filename
                if local_path.exists():
                    photo_target = FSInputFile(str(local_path))
                elif Path(raw_img).exists():
                    photo_target = FSInputFile(raw_img)

        if photo_target:
            sent_msg = await bot.send_photo(
                chat_id=channel_id,
                photo=photo_target,
                caption=caption,
                parse_mode="HTML",
                reply_markup=keyboard,
            )
        else:
            sent_msg = await bot.send_message(
                chat_id=channel_id,
                text=caption,
                parse_mode="HTML",
                reply_markup=keyboard,
            )

        product.is_channel_posted = True
        product.channel_posted_at = datetime.now(timezone.utc).replace(tzinfo=None)
        product.channel_message_id = sent_msg.message_id
        await session.commit()

        logger.info(
            f"Published product #{product.id} ({product.title}) to channel {channel_id} (msg #{sent_msg.message_id})"
        )
        return {
            "success": True,
            "message_id": sent_msg.message_id,
            "channel": channel_id,
            "mini_app_url": mini_app_url,
            "is_channel_posted": True,
            "channel_posted_at": product.channel_posted_at.strftime("%Y/%m/%d %H:%M"),
        }
    except Exception as e:
        logger.error(
            f"Failed to publish product #{product.id} to channel {channel_id}: {e}"
        )
        return {"success": False, "error": f"خطا در ارسال به کانال: {str(e)}"}


async def auto_post_product_if_enabled(
    bot: Bot, session: AsyncSession, product_id: int
) -> Optional[Dict[str, Any]]:
    """Hook called upon product creation. Publishes product to channel if auto-posting is active."""
    try:
        conf = await get_channel_config(session)
        if conf["auto_post"] and conf["channel_id"]:
            return await send_product_to_channel(bot, session, product_id)
    except Exception as e:
        logger.warning(f"auto_post_product_if_enabled failed for #{product_id}: {e}")
    return None


async def check_channel_message_exists(
    bot: Bot, channel_id: str, message_id: int, reply_markup=None
) -> Tuple[Optional[bool], Optional[str]]:
    """
    Checks if a message still exists in a Telegram channel.
    Uses bot.edit_message_reply_markup to test without changing caption or destroying markup.
    Returns:
      (True, None) - message is alive in Telegram
      (False, 'deleted') - message was deleted in Telegram
      (None, error_detail) - channel access, permissions, or network error
    """
    try:
        await bot.edit_message_reply_markup(
            chat_id=channel_id,
            message_id=message_id,
            reply_markup=reply_markup,
        )
        return True, None
    except TelegramBadRequest as e:
        err = str(e).lower()
        if "message is not modified" in err:
            return True, None
        if any(
            k in err
            for k in [
                "message to edit not found",
                "message not found",
                "message_id_invalid",
                "message can't be edited",
            ]
        ):
            return False, "deleted"
        return None, str(e)
    except Exception as e:
        logger.warning(
            f"Error checking channel message #{message_id} in {channel_id}: {e}"
        )
        return None, str(e)


async def verify_product_channel_post(
    bot: Bot, session: AsyncSession, product_id: int
) -> Dict[str, Any]:
    """
    Verifies if a product's Telegram channel post is still alive or was deleted in Telegram.
    If deleted, automatically resets is_channel_posted=False so the panel knows and can re-post.
    """
    res = await session.execute(
        select(Product)
        .options(selectinload(Product.category), selectinload(Product.variations))
        .where(Product.id == product_id)
    )
    product = res.scalar_one_or_none()
    if not product:
        return {"success": False, "error": "محصول مورد نظر یافت نشد."}

    if not product.is_channel_posted or not product.channel_message_id:
        return {
            "success": True,
            "status": "unposted",
            "is_channel_posted": False,
            "message": "این کالا در حال حاضر در کانال منتشر نشده است.",
        }

    conf = await get_channel_config(session)
    channel_id = conf.get("channel_id")
    if not channel_id:
        return {"success": False, "error": "شناسه کانال در تنظیمات مشخص نشده است."}

    bot_user = conf["bot_username"]
    if not bot_user:
        try:
            bot_info = await bot.get_me()
            bot_user = bot_info.username or ""
        except Exception:
            bot_user = ""

    _, keyboard, _ = format_channel_product_post(
        product=product,
        bot_username=bot_user,
        app_short_name=conf["app_short_name"],
        webapp_url=settings.clean_webapp_url,
    )

    exists, reason = await check_channel_message_exists(
        bot=bot,
        channel_id=channel_id,
        message_id=product.channel_message_id,
        reply_markup=keyboard,
    )

    if exists is True:
        return {
            "success": True,
            "status": "alive",
            "exists": True,
            "deleted": False,
            "is_channel_posted": True,
            "channel_message_id": product.channel_message_id,
            "message": "پست این کالا در کانال تلگرام موجود و فعال است.",
        }
    elif exists is False:
        old_id = product.channel_message_id
        product.is_channel_posted = False
        product.channel_message_id = None
        product.channel_posted_at = None
        await session.commit()
        logger.info(
            f"Detected deleted channel post for product #{product.id} ({product.title}, old msg #{old_id}). Reset channel status."
        )
        return {
            "success": True,
            "status": "deleted_in_telegram",
            "exists": False,
            "deleted": True,
            "is_channel_posted": False,
            "was_deleted": True,
            "message": "پست این کالا در تلگرام حذف شده بود! وضعیت آن در پنل اصلاح شد و اکنون آماده ارسال مجدد است.",
        }
    else:
        return {
            "success": False,
            "error": f"عدم امکان بررسی پیام در کانال: {reason}",
        }


async def verify_all_channel_posts(bot: Bot, session: AsyncSession) -> Dict[str, Any]:
    """
    Scans all products marked as posted to the Telegram channel.
    Detects if any messages were deleted from the channel and resets their status in the panel.
    """
    conf = await get_channel_config(session)
    channel_id = conf.get("channel_id")
    if not channel_id:
        return {"success": False, "error": "شناسه کانال در تنظیمات مشخص نشده است."}

    res = await session.execute(
        select(Product)
        .options(selectinload(Product.category), selectinload(Product.variations))
        .where(
            Product.is_channel_posted.is_(True),
            Product.channel_message_id.isnot(None),
        )
        .order_by(Product.id.asc())
    )
    products = res.scalars().all()
    if not products:
        return {
            "success": True,
            "total_checked": 0,
            "alive_count": 0,
            "deleted_count": 0,
            "message": "هیچ پست فعالی برای بررسی در کانال وجود ندارد.",
        }

    bot_user = conf["bot_username"]
    if not bot_user:
        try:
            bot_info = await bot.get_me()
            bot_user = bot_info.username or ""
        except Exception:
            bot_user = ""

    alive_count = 0
    deleted_count = 0
    deleted_items = []

    for p in products:
        _, keyboard, _ = format_channel_product_post(
            product=p,
            bot_username=bot_user,
            app_short_name=conf["app_short_name"],
            webapp_url=settings.clean_webapp_url,
        )
        exists, _ = await check_channel_message_exists(
            bot=bot,
            channel_id=channel_id,
            message_id=p.channel_message_id,
            reply_markup=keyboard,
        )
        if exists is True:
            alive_count += 1
        elif exists is False:
            deleted_count += 1
            deleted_items.append({"id": p.id, "title": p.title})
            p.is_channel_posted = False
            p.channel_message_id = None
            p.channel_posted_at = None

        await asyncio.sleep(0.35)

    if deleted_count > 0:
        await session.commit()

    return {
        "success": True,
        "total_checked": len(products),
        "alive_count": alive_count,
        "deleted_count": deleted_count,
        "deleted_detected": deleted_count,
        "deleted_items": deleted_items,
        "message": f"بررسی پایان یافت: {alive_count} پیام فعال، {deleted_count} پیام حذف‌شده در تلگرام شناسایی و در پنل اصلاح شدند.",
    }
