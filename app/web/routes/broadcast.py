import os
import uuid
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Request, Depends, Form, File, UploadFile, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.future import select
from sqlalchemy import desc, or_
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
import jdatetime

from app.database import get_db
from app.models.user import User, CustomerType
from app.models.broadcast import BroadcastLog
from app.web.auth import require_permission
from app.models.admin_user import AdminUser
from app.bot.bot_instance import bot
from app.services.broadcast import (
    get_audience_counts,
    get_audience_users,
    send_telegram_broadcast,
)
from app.utils.security import is_valid_image

logger = logging.getLogger("store_bot.routes.broadcast")

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()

UPLOAD_DIR = Path("uploads/broadcasts")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


@router.get("/broadcast", response_class=HTMLResponse)
async def broadcast_page(
    request: Request,
    admin: AdminUser = Depends(require_permission("broadcast")),
    db: AsyncSession = Depends(get_db),
):
    """Admin Message Broadcast & Notification Center page"""
    counts = await get_audience_counts(db)

    # Fetch recent broadcast logs
    logs_res = await db.execute(
        select(BroadcastLog)
        .options(selectinload(BroadcastLog.target_user))
        .order_by(desc(BroadcastLog.created_at))
        .limit(20)
    )
    logs = logs_res.scalars().all()

    # Pre-format logs for template
    formatted_logs = []
    for l in logs:
        j_date = ""
        if l.created_at:
            try:
                j_date = jdatetime.datetime.fromgregorian(
                    datetime=l.created_at
                ).strftime("%Y/%m/%d %H:%M")
            except Exception:
                j_date = str(l.created_at)[:16]

        target_titles = {
            "ALL": "📢 همگانی (همه کاربران)",
            "RETAIL": "👤 مشتریان عادی",
            "WHOLESALE": "💼 همکاران / عمده‌فروشان",
            "HAS_ORDERS": "🛍️ خریداران قبلی",
            "HAS_WALLET": "💰 دارندگان کیف پول",
            "DIRECT_USER": f"🎯 کاربر انتخابی ({l.target_user.full_name if l.target_user else l.target_user_id})",
        }

        formatted_logs.append(
            {
                "id": l.id,
                "target_title": target_titles.get(l.target_type, l.target_type),
                "target_type": l.target_type,
                "message_snippet": l.message_text[:60]
                + ("..." if len(l.message_text) > 60 else ""),
                "full_message": l.message_text,
                "has_photo": l.has_photo,
                "photo_url": l.photo_url,
                "button_text": l.button_text,
                "button_url": l.button_url,
                "total_recipients": l.total_recipients,
                "sent_count": l.sent_count,
                "failed_count": l.failed_count,
                "sender_admin": l.sender_admin,
                "created_at": j_date,
            }
        )

    return templates.TemplateResponse(
        request=request,
        name="broadcast.html",
        context={
            "active_page": "broadcast",
            "current_admin": admin,
            "counts": counts,
            "logs": formatted_logs,
            "admin_name": admin.full_name or admin.username,
        },
    )


@router.get("/api/broadcast/audience-counts")
async def api_audience_counts(
    admin: AdminUser = Depends(require_permission("broadcast")),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve real-time user counts per segment"""
    counts = await get_audience_counts(db)
    return JSONResponse({"success": True, "counts": counts})


@router.get("/api/broadcast/users-search")
async def api_users_search(
    q: Optional[str] = None,
    admin: AdminUser = Depends(require_permission("broadcast")),
    db: AsyncSession = Depends(get_db),
):
    """Search users for direct message picker"""
    if not q or len(q.strip()) < 1:
        # Return top 20 recent users
        res = await db.execute(
            select(User)
            .where(User.telegram_id.isnot(None), User.is_blocked.is_(False))
            .order_by(desc(User.id))
            .limit(20)
        )
    else:
        term = f"%{q.strip()}%"
        conds = [
            User.full_name.ilike(term),
            User.username.ilike(term),
            User.phone_number.ilike(term),
        ]
        if q.strip().isdigit():
            conds.append(User.telegram_id == int(q.strip()))

        res = await db.execute(
            select(User)
            .where(
                User.telegram_id.isnot(None), User.is_blocked.is_(False), or_(*conds)
            )
            .order_by(desc(User.id))
            .limit(25)
        )

    users = res.scalars().all()
    data = []
    for u in users:
        role_title = "همکار" if u.customer_type == CustomerType.WHOLESALE else "عادی"
        data.append(
            {
                "id": u.id,
                "telegram_id": u.telegram_id,
                "full_name": u.full_name or "بدون نام",
                "username": f"@{u.username}" if u.username else "-",
                "phone_number": u.phone_number or "-",
                "role": role_title,
                "wallet": u.wallet_balance_irr,
            }
        )

    return JSONResponse({"success": True, "users": data})


@router.post("/api/broadcast/send")
async def api_send_broadcast(
    target_type: str = Form(...),
    target_user_id: Optional[int] = Form(None),
    message_text: str = Form(...),
    button_text: Optional[str] = Form(None),
    button_url: Optional[str] = Form(None),
    photo: Optional[UploadFile] = File(None),
    admin: AdminUser = Depends(require_permission("broadcast")),
    db: AsyncSession = Depends(get_db),
):
    """Send broadcast or direct message to targeted Telegram users"""
    clean_text = message_text.strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="متن پیام نمی‌تواند خالی باشد.")

    valid_targets = [
        "ALL",
        "RETAIL",
        "WHOLESALE",
        "HAS_ORDERS",
        "HAS_WALLET",
        "DIRECT_USER",
    ]
    if target_type not in valid_targets:
        raise HTTPException(status_code=400, detail="نوع مخاطب نامعتبر است.")

    if target_type == "DIRECT_USER" and not target_user_id:
        raise HTTPException(
            status_code=400, detail="لطفاً کاربر مقصد را انتخاب فرمایید."
        )

    # Process optional photo upload
    photo_path = None
    photo_web_url = None
    if photo and photo.filename:
        ext = os.path.splitext(photo.filename)[1].lower()
        if ext in [".jpg", ".jpeg", ".png", ".webp"]:
            content = await photo.read()
            # SEC: Validate magic bytes — reject disguised executables/scripts
            if not is_valid_image(content):
                raise HTTPException(
                    status_code=400,
                    detail="فایل تصویر ارسالی معتبر نیست (فرمت‌های مجاز: JPEG, PNG, WEBP).",
                )
            # SEC: Enforce max 5 MB on broadcast photos
            MAX_PHOTO_SIZE = 5 * 1024 * 1024
            if len(content) > MAX_PHOTO_SIZE:
                raise HTTPException(
                    status_code=413,
                    detail="حجم تصویر انتخابی بیش از حد مجاز است (حداکثر ۵ مگابایت).",
                )
            saved_filename = f"bc_{uuid.uuid4().hex[:12]}{ext}"
            file_dest = UPLOAD_DIR / saved_filename
            with open(file_dest, "wb") as f:
                f.write(content)
            photo_path = str(file_dest)
            photo_web_url = f"/uploads/broadcasts/{saved_filename}"

    # Get target users
    users = await get_audience_users(db, target_type, target_user_id)
    if not users:
        raise HTTPException(
            status_code=404, detail="هیچ کاربر فعالی با مشخصات انتخاب‌شده یافت نشد."
        )

    # Validate button if provided
    clean_btn_text = (
        button_text.strip() if button_text and button_text.strip() else None
    )
    clean_btn_url = button_url.strip() if button_url and button_url.strip() else None
    if clean_btn_text and not clean_btn_url:
        clean_btn_url = "https://t.me"  # fallback url if missing
    # SEC: Block dangerous URI schemes in button URLs (javascript:, data:, etc.)
    if clean_btn_url and not clean_btn_url.lower().startswith(
        ("https://", "http://", "tg://", "tel:", "mailto:")
    ):
        raise HTTPException(
            status_code=400,
            detail="آدرس دکمه پیام باید با https://, http://, tg://, tel: یا mailto: شروع شود.",
        )

    # Dispatch messages
    sent_count, failed_count = await send_telegram_broadcast(
        bot=bot,
        users=users,
        text=clean_text,
        photo_path=photo_path,
        button_text=clean_btn_text,
        button_url=clean_btn_url,
    )

    # Record log
    log = BroadcastLog(
        target_type=target_type,
        target_user_id=target_user_id,
        message_text=clean_text,
        has_photo=bool(photo_path),
        photo_url=photo_web_url,
        button_text=clean_btn_text,
        button_url=clean_btn_url,
        total_recipients=len(users),
        sent_count=sent_count,
        failed_count=failed_count,
        sender_admin=admin.full_name or admin.username,
        created_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )
    db.add(log)
    await db.commit()

    return JSONResponse(
        {
            "success": True,
            "message": f"پیام با موفقیت به {sent_count} کاربر ارسال گردید. (خطا: {failed_count})",
            "sent_count": sent_count,
            "failed_count": failed_count,
            "total": len(users),
        }
    )
