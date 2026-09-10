import os
import shutil
import gzip
import zipfile
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Literal
import jdatetime
from aiogram import Bot
from aiogram.types import FSInputFile
from sqlalchemy.future import select

from app.config import settings, BASE_DIR
from app.database import get_session_context
from app.models.setting import AppSetting
from app.services.reporting import get_supergroup_config

logger = logging.getLogger("store_bot.backup")

def get_database_file_path() -> Optional[Path]:
    """Resolves and returns the local SQLite database file path, if using SQLite."""
    db_url = settings.DATABASE_URL
    if "sqlite" not in db_url:
        return None

    raw_path = db_url.split("sqlite+aiosqlite:///")[-1].split("?")[0]
    db_file = Path(raw_path)
    if not db_file.is_absolute():
        clean_rel = raw_path.lstrip("./")
        db_file = BASE_DIR / clean_rel
    return db_file

def cleanup_old_backups(backup_dir: Path, max_keep: int = 20):
    """Retains the most recent backup files to prevent disk exhaustion."""
    try:
        files = sorted(backup_dir.glob("store_backup_*"), key=lambda f: f.stat().st_mtime)
        files += sorted(backup_dir.glob("full_store_backup_*"), key=lambda f: f.stat().st_mtime)
        if len(files) > max_keep:
            for old_file in files[:-max_keep]:
                try:
                    old_file.unlink()
                except Exception:
                    pass
    except Exception as e:
        logger.warning(f"Failed to cleanup old backups: {e}")

async def create_database_backup() -> Optional[Path]:
    """
    Creates a compressed (.gz) backup copy of the current SQLite database file.
    Returns the Path to the backup file or None.
    """
    db_file = get_database_file_path()
    if not db_file or not db_file.exists():
        logger.warning(f"Database file not found for backup (URL: {settings.DATABASE_URL})")
        return None

    backup_dir = settings.DATA_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y%m%d_%H%M%S")
    backup_filename = f"store_backup_{timestamp}.sqlite.gz"
    backup_path = backup_dir / backup_filename

    try:
        with open(db_file, 'rb') as f_in:
            with gzip.open(backup_path, 'wb') as f_out:
                shutil.copyfileobj(f_in, f_out)

        cleanup_old_backups(backup_dir)
        logger.info(f"Database backup created: {backup_path} ({backup_path.stat().st_size / 1024:.1f} KB)")
        return backup_path
    except Exception as e:
        logger.error(f"Failed to create database backup: {e}")
        return None

async def create_full_system_backup() -> Optional[Path]:
    """
    Creates a comprehensive ZIP archive containing:
    1. The SQLite database (store.db)
    2. All uploaded media files in uploads/ (branding logos, product photos, receipts, broadcasts)
    3. manifest.json with store details, timestamps, and file counts
    """
    db_file = get_database_file_path()
    backup_dir = settings.DATA_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y%m%d_%H%M%S")
    backup_filename = f"full_store_backup_{timestamp}.zip"
    backup_path = backup_dir / backup_filename

    uploads_dir = settings.UPLOAD_DIR
    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M:%S")

    try:
        with zipfile.ZipFile(backup_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            # 1. Archive database
            if db_file and db_file.exists():
                zipf.write(db_file, arcname="database/store.db")

            # 2. Archive .env configuration file
            env_file = BASE_DIR / ".env"
            has_env = False
            if env_file.exists():
                zipf.write(env_file, arcname=".env")
                zipf.write(env_file, arcname="config/.env")
                has_env = True

            # 3. Archive all uploads (branding, products, receipts, broadcasts)
            media_count = 0
            if uploads_dir.exists():
                for root, _, files in os.walk(uploads_dir):
                    for file in files:
                        if file == ".DS_Store" or file.endswith(".tmp"):
                            continue
                        full_path = Path(root) / file
                        rel_path = full_path.relative_to(uploads_dir)
                        zipf.write(full_path, arcname=f"uploads/{rel_path}")
                        media_count += 1

            # 4. Create manifest
            manifest = {
                "backup_type": "full_system",
                "timestamp": timestamp,
                "shamsi_date": j_now,
                "store_name": getattr(settings, "STORE_NAME", "فروشگاه آنلاین"),
                "has_database": bool(db_file and db_file.exists()),
                "has_env": has_env,
                "total_media_files": media_count,
                "system_version": "2.0",
                "contents": [
                    "database/store.db: کل اطلاعات دیتابیس (محصولات، سفارش‌ها، کاربران، تنظیمات برند)",
                    ".env / config/.env: کلیه متغیرهای محیطی، توکن ربات و کلیدهای امنیتی سرور",
                    "uploads/: تصاویر لوگو و برند، عکس محصولات، فیش‌های واریزی و برودکست‌ها"
                ]
            }
            zipf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

        cleanup_old_backups(backup_dir)
        size_kb = backup_path.stat().st_size / 1024.0
        logger.info(f"Full system backup created: {backup_path} ({size_kb:.1f} KB, {media_count} media files, env: {has_env})")
        return backup_path
    except Exception as e:
        logger.error(f"Failed to create full system backup: {e}")
        return None

async def send_daily_backup_to_telegram(bot: Bot, backup_type: Literal["db", "full"] = "db"):
    """
    Creates backup and sends the file to the Supergroup.
    Sends to topic_backups_id or fallback to topic_orders_id.
    """
    async with get_session_context() as session:
        sg_conf = await get_supergroup_config(session)
        supergroup_id = sg_conf["supergroup_id"]
        topic_id = sg_conf.get("topic_backups_id") or sg_conf.get("topic_orders_id")

    if not supergroup_id:
        logger.info("SUPERGROUP_ID is not configured. Skipping backup telegram transmission.")
        return

    if backup_type == "full":
        backup_file = await create_full_system_backup()
        is_full = True
    else:
        backup_file = await create_database_backup()
        is_full = False

    if not backup_file or not backup_file.exists():
        return

    file_size_bytes = backup_file.stat().st_size
    file_size_mb = file_size_bytes / (1024.0 * 1024.0)

    # Telegram bot 50MB limit
    if file_size_bytes > 49 * 1024 * 1024:
        logger.warning(f"Backup file exceeds 49MB ({file_size_mb:.2f} MB). Cannot send via Telegram bot.")
        if is_full:
            # Fallback to database backup
            return await send_daily_backup_to_telegram(bot, backup_type="db")
        return

    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")
    type_title = "کامل سیستم (دیتابیس + .env + مدیا و برند)" if is_full else "دیتابیس فروشگاه"
    contents_desc = "دیتابیس کامل + فایل تنظیمات .env + کلیه تصاویر کالاها، لوگوی برند و فیش‌های واریزی" if is_full else "اطلاعات کاربران، سفارشات، محصولات، تراکنش‌ها و تنظیمات برند"

    caption = (
        f"💾 <b>پشتیبان‌گیری {type_title}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🗓 <b>تاریخ تهیه بکاپ:</b> {j_now}\n"
        f"📁 <b>حجم فایل:</b> {file_size_mb:.2f} مگابایت ({file_size_bytes / 1024:.1f} KB)\n"
        f"🛡 <b>محتویات:</b> {contents_desc}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"✨ فایل پشتیبان به صورت امن در تاپیک بکاپ‌ها آرشیو شد."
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
        logger.info(f"Backup document sent to Supergroup {supergroup_id} (topic: {topic_id})")
    except Exception as e:
        logger.error(f"Failed to send backup document to Telegram: {e}")

async def send_backup_to_chat(bot: Bot, chat_id: int, backup_type: Literal["db", "full"] = "db") -> bool:
    """
    Creates an on-demand database or full backup and sends it directly to the specified chat_id.
    """
    if backup_type == "full":
        backup_file = await create_full_system_backup()
        is_full = True
    else:
        backup_file = await create_database_backup()
        is_full = False

    if not backup_file or not backup_file.exists():
        return False

    file_size_bytes = backup_file.stat().st_size
    file_size_mb = file_size_bytes / (1024.0 * 1024.0)

    if file_size_bytes > 49 * 1024 * 1024:
        logger.warning(f"Backup file exceeds 49MB ({file_size_mb:.2f} MB). Cannot send via Telegram.")
        await bot.send_message(
            chat_id,
            f"⚠️ <b>حجم فایل پشتیبان ({file_size_mb:.1f} MB) از سقف ۵۰ مگابایت تلگرام بیشتر است.</b>\n\n"
            f"لطفاً فایل بکاپ کامل را مستقیماً از بخش تنظیمات وب‌پنل مدیریت دانلود فرمایید.",
            parse_mode="HTML"
        )
        return False

    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")
    type_title = "کامل سیستم (دیتابیس + .env + مدیا و برند)" if is_full else "دیتابیس فروشگاه"
    format_desc = "آرشیو فشرده ZIP حاوی دیتابیس، فایل .env و پوشه uploads" if is_full else "SQLite فشرده شده با Gzip (.sqlite.gz)"

    caption = (
        f"💾 <b>فایل پشتیبان {type_title} (درخواست مدیریت)</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🗓 <b>زمان:</b> {j_now}\n"
        f"📁 <b>حجم:</b> {file_size_mb:.2f} MB\n"
        f"📦 <b>فرمت:</b> {format_desc}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"✅ نسخه پشتیبان با موفقیت ایجاد شد."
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
