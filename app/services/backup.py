import os
import shutil
import gzip
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
import jdatetime
from aiogram import Bot
from aiogram.types import FSInputFile
from sqlalchemy.future import select

from app.config import settings, BASE_DIR
from app.database import get_session_context
from app.models.setting import AppSetting
from app.services.reporting import get_supergroup_config

logger = logging.getLogger("store_bot.backup")

async def create_database_backup() -> Optional[Path]:
    """
    Creates a compressed (.gz) backup copy of the current database file.
    Returns the Path to the backup file or None.
    """
    db_url = settings.DATABASE_URL
    if "sqlite" not in db_url:
        logger.info("Automatic file backup is optimized for SQLite. For PostgreSQL, pg_dump should be used.")
        return None

    # Find sqlite database file path
    raw_path = db_url.split("sqlite+aiosqlite:///")[-1].split("?")[0]
    db_file = Path(raw_path)
    if not db_file.is_absolute():
        clean_rel = raw_path.lstrip("./")
        db_file = BASE_DIR / clean_rel

    if not db_file.exists():
        logger.warning(f"Database file not found at {db_file}")
        return None

    backup_dir = settings.DATA_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y%m%d_%H%M%S")
    backup_filename = f"store_backup_{timestamp}.sqlite.gz"
    backup_path = backup_dir / backup_filename

    try:
        # Gzip compress database file
        with open(db_file, 'rb') as f_in:
            with gzip.open(backup_path, 'wb') as f_out:
                shutil.copyfileobj(f_in, f_out)
        logger.info(f"Database backup created: {backup_path} ({backup_path.stat().st_size / 1024:.1f} KB)")
        return backup_path
    except Exception as e:
        logger.error(f"Failed to create database backup: {e}")
        return None

async def send_daily_backup_to_telegram(bot: Bot):
    """
    Creates database backup and sends the file to the Supergroup.
    Sends to topic_orders_id or a dedicated topic.
    """
    async with get_session_context() as session:
        sg_conf = await get_supergroup_config(session)
        supergroup_id = sg_conf["supergroup_id"]
        # Target topic: dedicated topic_backups_id first, fallback to topic_orders_id
        topic_id = sg_conf.get("topic_backups_id") or sg_conf.get("topic_orders_id")

    if not supergroup_id:
        logger.info("SUPERGROUP_ID is not configured. Skipping backup telegram transmission.")
        return

    backup_file = await create_database_backup()
    if not backup_file or not backup_file.exists():
        return

    file_size_kb = backup_file.stat().st_size / 1024.0
    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")

    caption = (
        f"💾 <b>پشتیبان‌گیری خودکار روزانه دیتابیس فروشگاه</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🗓 <b>تاریخ تهیه بکاپ:</b> {j_now}\n"
        f"📁 <b>حجم فایل فشرده:</b> {file_size_kb:.1f} کیلوبایت\n"
        f"🛡 <b>محتویات:</b> کل اطلاعات کاربران، سفارشات، محصولات و تراکنش‌ها\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"✨ فایل پشتیبان دیتابیس به صورت امن در تاپیک بکاپ‌ها آرشیو شد."
    )

    try:
        doc = FSInputFile(str(backup_file), filename=backup_file.name)
        kwargs = {
            "chat_id": supergroup_id,
            "document": doc,
            "caption": caption,
            "parse_mode": "HTML"
        }
        if topic_id:
            kwargs["message_thread_id"] = topic_id

        await bot.send_document(**kwargs)
        logger.info(f"Daily backup document sent to Supergroup {supergroup_id} (topic: {topic_id})")
    except Exception as e:
        logger.error(f"Failed to send backup document to Telegram: {e}")

async def send_backup_to_chat(bot: Bot, chat_id: int) -> bool:
    """
    Creates an on-demand database backup and sends it directly to the specified chat_id (e.g. Admin private chat).
    """
    backup_file = await create_database_backup()
    if not backup_file or not backup_file.exists():
        return False

    file_size_kb = backup_file.stat().st_size / 1024.0
    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")

    caption = (
        f"💾 <b>فایل پشتیبان دیتابیس فروشگاه (درخواست مدیریت)</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🗓 <b>زمان:</b> {j_now}\n"
        f"📁 <b>حجم:</b> {file_size_kb:.1f} KB\n"
        f"📦 <b>فرمت:</b> SQLite فشرده شده با الگوریتم Gzip (.sqlite.gz)\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"✅ نسخه پشتیبان کامل سیستم با موفقیت ایجاد شد."
    )

    try:
        doc = FSInputFile(str(backup_file), filename=backup_file.name)
        await bot.send_document(
            chat_id=chat_id,
            document=doc,
            caption=caption,
            parse_mode="HTML"
        )
        return True
    except Exception as e:
        logger.error(f"Failed to send backup to chat {chat_id}: {e}")
        return False
