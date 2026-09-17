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

from app.config import settings, BASE_DIR
from app.database import get_session_context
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


def cleanup_old_backups(backup_dir: Path, max_keep: int = 15):
    """Retains the most recent backup files per category to prevent disk exhaustion."""
    try:
        for pattern in (
            "store_backup_*",
            "full_store_backup_*",
            "pre_restore_safety_backup_*",
        ):
            matched = sorted(backup_dir.glob(pattern), key=lambda f: f.stat().st_mtime)
            if len(matched) > max_keep:
                for old_file in matched[:-max_keep]:
                    try:
                        old_file.unlink()
                    except Exception:
                        pass
    except Exception as e:
        logger.warning(f"Failed to cleanup old backups: {e}")


async def create_database_backup(prefix: str = "store_backup") -> Optional[Path]:
    """
    Creates a compressed (.gz) backup copy of the current SQLite database file.
    Returns the Path to the backup file or None.
    """
    db_file = get_database_file_path()
    if not db_file or not db_file.exists():
        logger.warning(
            f"Database file not found for backup (URL: {settings.DATABASE_URL})"
        )
        return None

    backup_dir = settings.DATA_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    timestamp = (
        datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y%m%d_%H%M%S_%f")
    )
    backup_filename = f"{prefix}_{timestamp}.sqlite.gz"
    backup_path = backup_dir / backup_filename

    try:
        with open(db_file, "rb") as f_in:
            with gzip.open(backup_path, "wb") as f_out:
                shutil.copyfileobj(f_in, f_out)

        cleanup_old_backups(backup_dir)
        logger.info(
            f"Database backup created: {backup_path} ({backup_path.stat().st_size / 1024:.1f} KB)"
        )
        return backup_path
    except Exception as e:
        logger.error(f"Failed to create database backup: {e}")
        return None


async def create_full_system_backup(
    prefix: str = "full_store_backup",
) -> Optional[Path]:
    """
    Creates a comprehensive ZIP archive containing:
    1. The SQLite database (store.db)
    2. All uploaded media files in uploads/ (branding logos, product photos, receipts, broadcasts)
    3. manifest.json with store details, timestamps, and file counts
    """
    db_file = get_database_file_path()
    backup_dir = settings.DATA_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    timestamp = (
        datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y%m%d_%H%M%S_%f")
    )
    backup_filename = f"{prefix}_{timestamp}.zip"
    backup_path = backup_dir / backup_filename

    uploads_dir = settings.UPLOAD_DIR
    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M:%S")

    try:
        with zipfile.ZipFile(backup_path, "w", zipfile.ZIP_DEFLATED) as zipf:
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
                    "uploads/: تصاویر لوگو و برند، عکس محصولات، فیش‌های واریزی و برودکست‌ها",
                ],
            }
            zipf.writestr(
                "manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2)
            )

        cleanup_old_backups(backup_dir)
        size_kb = backup_path.stat().st_size / 1024.0
        logger.info(
            f"Full system backup created: {backup_path} ({size_kb:.1f} KB, {media_count} media files, env: {has_env})"
        )
        return backup_path
    except Exception as e:
        logger.error(f"Failed to create full system backup: {e}")
        return None


async def send_daily_backup_to_telegram(
    bot: Bot, backup_type: Literal["db", "full"] = "db"
):
    """
    Creates backup and sends the file to the Supergroup.
    Sends to topic_backups_id or fallback to topic_orders_id.
    """
    async with get_session_context() as session:
        sg_conf = await get_supergroup_config(session)
        supergroup_id = sg_conf["supergroup_id"]
        topic_id = sg_conf.get("topic_backups_id") or sg_conf.get("topic_orders_id")

    if not supergroup_id:
        logger.info(
            "SUPERGROUP_ID is not configured. Skipping backup telegram transmission."
        )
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
        logger.warning(
            f"Backup file exceeds 49MB ({file_size_mb:.2f} MB). Cannot send via Telegram bot."
        )
        if is_full:
            # Fallback to database backup
            return await send_daily_backup_to_telegram(bot, backup_type="db")
        return

    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")
    type_title = (
        "کامل سیستم (دیتابیس + .env + مدیا و برند)" if is_full else "دیتابیس فروشگاه"
    )
    contents_desc = (
        "دیتابیس کامل + فایل تنظیمات .env + کلیه تصاویر کالاها، لوگوی برند و فیش‌های واریزی"
        if is_full
        else "اطلاعات کاربران، سفارشات، محصولات، تراکنش‌ها و تنظیمات برند"
    )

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
            "parse_mode": "HTML",
        }
        if topic_id:
            kwargs["message_thread_id"] = topic_id

        await bot.send_document(**kwargs)
        logger.info(
            f"Backup document sent to Supergroup {supergroup_id} (topic: {topic_id})"
        )
    except Exception as e:
        logger.error(f"Failed to send backup document to Telegram: {e}")


async def send_backup_to_chat(
    bot: Bot, chat_id: int, backup_type: Literal["db", "full"] = "db"
) -> bool:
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
        logger.warning(
            f"Backup file exceeds 49MB ({file_size_mb:.2f} MB). Cannot send via Telegram."
        )
        await bot.send_message(
            chat_id,
            f"⚠️ <b>حجم فایل پشتیبان ({file_size_mb:.1f} MB) از سقف ۵۰ مگابایت تلگرام بیشتر است.</b>\n\n"
            f"لطفاً فایل بکاپ کامل را مستقیماً از بخش تنظیمات وب‌پنل مدیریت دانلود فرمایید.",
            parse_mode="HTML",
        )
        return False

    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")
    type_title = (
        "کامل سیستم (دیتابیس + .env + مدیا و برند)" if is_full else "دیتابیس فروشگاه"
    )
    format_desc = (
        "آرشیو فشرده ZIP حاوی دیتابیس، فایل .env و پوشه uploads"
        if is_full
        else "SQLite فشرده شده با Gzip (.sqlite.gz)"
    )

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
            chat_id=chat_id, document=doc, caption=caption, parse_mode="HTML"
        )
        return True
    except Exception as e:
        logger.error(f"Failed to send backup to chat {chat_id}: {e}")
        return False


SQLITE_MAGIC_HEADER = b"SQLite format 3\x00"


def is_valid_sqlite_file(file_path: Path) -> bool:
    """Checks if the file begins with standard SQLite format magic bytes."""
    try:
        if not file_path.exists() or file_path.stat().st_size < 100:
            return False
        with open(file_path, "rb") as f:
            header = f.read(16)
            return header == SQLITE_MAGIC_HEADER
    except Exception:
        return False


def is_safe_zip_path(base_dir: Path, rel_path: str) -> bool:
    """Protects against Zip Slip / path traversal attacks."""
    try:
        resolved_base = base_dir.resolve()
        resolved_target = (base_dir / rel_path).resolve()
        return resolved_target.is_relative_to(resolved_base)
    except Exception:
        return False


async def restore_system_backup(
    backup_file_path: Path, restore_env: bool = False
) -> dict:
    """
    Restores the system from a backup archive (.zip, .sqlite.gz, or .sqlite/.db):
    1. Creates an automatic pre-restore safety backup of current data.
    2. Gracefully disposes active SQLAlchemy database connections.
    3. Validates and replaces SQLite database file (store.db).
    4. Cleans up any existing SQLite WAL/SHM journal files.
    5. Restores uploaded media files (uploads/) if present in ZIP.
    6. Conditionally restores .env file if requested and present in ZIP.
    7. Flushes application caches.
    """
    if not backup_file_path.exists():
        raise FileNotFoundError(f"فایل بکاپ جهت بازیابی یافت نشد: {backup_file_path}")

    db_file = get_database_file_path()
    if not db_file:
        raise ValueError("بازیابی خودکار فقط برای پایگاه داده SQLite پشتیبانی می‌شود.")

    # 1. Create Pre-Restore Safety Backup
    safety_backup = await create_full_system_backup(prefix="pre_restore_safety_backup")
    safety_name = safety_backup.name if safety_backup else "نامشخص"

    temp_extract_dir = (
        settings.DATA_DIR
        / "backups"
        / f"restore_temp_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
    )
    temp_extract_dir.mkdir(parents=True, exist_ok=True)

    db_restored = False
    media_restored_count = 0
    env_restored = False

    try:
        from app.database import engine

        # A) ZIP Archive
        if zipfile.is_zipfile(backup_file_path):
            with zipfile.ZipFile(backup_file_path, "r") as zipf:
                namelist = zipf.namelist()

                # 1. Find and validate SQLite database in zip
                db_entry_name = None
                for candidate in ["database/store.db", "store.db", "data/store.db"]:
                    if candidate in namelist:
                        db_entry_name = candidate
                        break

                if not db_entry_name:
                    # Look for any .db or .sqlite in zip
                    for name in namelist:
                        if name.endswith(".db") or name.endswith(".sqlite"):
                            db_entry_name = name
                            break

                if db_entry_name:
                    extracted_db = temp_extract_dir / "extracted_store.db"
                    with zipf.open(db_entry_name) as src, open(
                        extracted_db, "wb"
                    ) as dst:
                        shutil.copyfileobj(src, dst)

                    if not is_valid_sqlite_file(extracted_db):
                        raise ValueError(
                            "فایل دیتابیس موجود در آرشیو ZIP فاقد ساختار استاندارد SQLite است."
                        )

                    # Safely replace database
                    await engine.dispose()
                    db_file.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(extracted_db, db_file)

                    # Remove stale journal/WAL files
                    wal_file = db_file.with_name(db_file.name + "-wal")
                    shm_file = db_file.with_name(db_file.name + "-shm")
                    if wal_file.exists():
                        try:
                            wal_file.unlink()
                        except Exception:
                            pass
                    if shm_file.exists():
                        try:
                            shm_file.unlink()
                        except Exception:
                            pass

                    db_restored = True
                else:
                    raise ValueError(
                        "هیچ فایل پایگاه داده‌ای (.db یا .sqlite) داخل فایل ZIP یافت نشد."
                    )

                # 2. Extract media uploads if present
                for name in namelist:
                    if name.startswith("uploads/") and not name.endswith("/"):
                        rel_path = name[len("uploads/") :]
                        if not rel_path or not is_safe_zip_path(
                            settings.UPLOAD_DIR, rel_path
                        ):
                            continue
                        target_file = settings.UPLOAD_DIR / rel_path
                        target_file.parent.mkdir(parents=True, exist_ok=True)
                        with zipf.open(name) as src, open(target_file, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        media_restored_count += 1

                # 3. Handle .env file
                env_candidate = None
                for candidate in [".env", "config/.env"]:
                    if candidate in namelist:
                        env_candidate = candidate
                        break

                if env_candidate:
                    if restore_env:
                        target_env = BASE_DIR / ".env"
                        with zipf.open(env_candidate) as src, open(
                            target_env, "wb"
                        ) as dst:
                            shutil.copyfileobj(src, dst)
                        env_restored = True
                    else:
                        preview_env = BASE_DIR / ".env.restored_preview"
                        with zipf.open(env_candidate) as src, open(
                            preview_env, "wb"
                        ) as dst:
                            shutil.copyfileobj(src, dst)

        # B) Gzip archive (.sqlite.gz or .gz)
        else:
            is_gz = False
            extracted_db = temp_extract_dir / "extracted_db.sqlite"
            try:
                with gzip.open(backup_file_path, "rb") as f_in:
                    with open(extracted_db, "wb") as f_out:
                        shutil.copyfileobj(f_in, f_out)
                is_gz = is_valid_sqlite_file(extracted_db)
            except Exception:
                is_gz = False

            if is_gz:
                await engine.dispose()
                db_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(extracted_db, db_file)

                wal_file = db_file.with_name(db_file.name + "-wal")
                shm_file = db_file.with_name(db_file.name + "-shm")
                if wal_file.exists():
                    try:
                        wal_file.unlink()
                    except Exception:
                        pass
                if shm_file.exists():
                    try:
                        shm_file.unlink()
                    except Exception:
                        pass

                db_restored = True

            # C) Raw SQLite file
            elif is_valid_sqlite_file(backup_file_path):
                await engine.dispose()
                db_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(backup_file_path, db_file)

                wal_file = db_file.with_name(db_file.name + "-wal")
                shm_file = db_file.with_name(db_file.name + "-shm")
                if wal_file.exists():
                    try:
                        wal_file.unlink()
                    except Exception:
                        pass
                if shm_file.exists():
                    try:
                        shm_file.unlink()
                    except Exception:
                        pass

                db_restored = True
            else:
                raise ValueError(
                    "فرمت فایل بکاپ نامعتبر است. تنها فایل‌های .zip یا .sqlite.gz یا .sqlite استاندارد مجاز می‌باشند."
                )

        # Invalidate dynamic storefront cache
        try:
            from app.services.cache import cache_delete
            import app.services.storefront_settings as sf_mod

            sf_mod._memory_sf_cache = None
            await cache_delete("storefront_dynamic_settings")
        except Exception as ce:
            logger.warning(f"Could not invalidate storefront cache after restore: {ce}")

        return {
            "success": True,
            "database_restored": db_restored,
            "media_files_restored": media_restored_count,
            "env_restored": env_restored,
            "safety_backup": safety_name,
            "message": "بازیابی نسخه پشتیبان با موفقیت انجام شد.",
        }

    finally:
        # Cleanup temporary files
        try:
            shutil.rmtree(temp_extract_dir, ignore_errors=True)
        except Exception:
            pass
