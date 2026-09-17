import logging
import html
from datetime import datetime
from pathlib import Path
from typing import Optional
from pydantic import BaseModel

from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.future import select
from sqlalchemy import func, desc, or_
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User, CustomerType
from app.models.order import OrderStatus
from app.models.wallet import WalletTransaction, WalletTransactionType
from app.web.auth import require_permission
from app.models.admin_user import AdminUser
from app.bot.bot_instance import bot
from app.services.excel_exporter import export_users_to_excel

logger = logging.getLogger("store_bot.routes.users")
router = APIRouter()

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


class WalletAdjustRequest(BaseModel):
    action: str  # "deposit" or "withdraw"
    amount: int  # Amount in Tomans
    description: Optional[str] = None


class PointsAdjustRequest(BaseModel):
    action: str  # "add" or "deduct"
    points: int
    description: Optional[str] = None
    notify_user: bool = True


class RoleUpdateRequest(BaseModel):
    role: str  # "RETAIL", "WHOLESALE", or "VISITOR"


class DirectMessageRequest(BaseModel):
    message: str


@router.get("/users", response_class=HTMLResponse)
async def users_list_page(
    request: Request,
    q: Optional[str] = None,
    role: Optional[str] = None,
    status_filter: Optional[str] = None,
    has_wallet: Optional[str] = None,
    admin: AdminUser = Depends(require_permission("users")),
    db: AsyncSession = Depends(get_db),
):
    """Admin Users Management List page with search and filters"""
    # 1. Summary Metrics
    total_users_res = await db.execute(select(func.count(User.id)))
    total_users_count = total_users_res.scalar() or 0

    wholesale_res = await db.execute(
        select(func.count(User.id)).where(
            User.customer_type == CustomerType.WHOLESALE.value
        )
    )
    wholesale_count = wholesale_res.scalar() or 0

    visitor_res = await db.execute(
        select(func.count(User.id)).where(
            User.customer_type == CustomerType.VISITOR.value
        )
    )
    visitor_count = visitor_res.scalar() or 0

    wallet_sum_res = await db.execute(
        select(func.coalesce(func.sum(User.wallet_balance_irr), 0))
    )
    total_wallet_irr = wallet_sum_res.scalar() or 0

    points_sum_res = await db.execute(
        select(func.coalesce(func.sum(User.loyalty_points), 0))
    )
    total_loyalty_points = points_sum_res.scalar() or 0

    blocked_res = await db.execute(
        select(func.count(User.id)).where(User.is_blocked.is_(True))
    )
    blocked_count = blocked_res.scalar() or 0

    # 2. Main Query
    query = (
        select(User)
        .options(selectinload(User.orders), selectinload(User.wallet_transactions))
        .order_by(desc(User.id))
    )

    if q and q.strip():
        search_term = f"%{q.strip()}%"
        # Check if search term is numeric for telegram_id matching
        numeric_id = int(q.strip()) if q.strip().isdigit() else None
        conditions = [
            User.full_name.ilike(search_term),
            User.username.ilike(search_term),
            User.phone_number.ilike(search_term),
        ]
        if numeric_id is not None:
            conditions.append(User.telegram_id == numeric_id)
        query = query.where(or_(*conditions))

    valid_roles = [
        CustomerType.RETAIL.value,
        CustomerType.WHOLESALE.value,
        CustomerType.VISITOR.value,
        "RETAIL",
        "WHOLESALE",
        "VISITOR",
    ]
    if role and role in valid_roles:
        query = query.where(User.customer_type == role)

    if status_filter == "blocked":
        query = query.where(User.is_blocked.is_(True))
    elif status_filter == "active":
        query = query.where(User.is_blocked.is_(False))

    if has_wallet == "1":
        query = query.where(User.wallet_balance_irr > 0)

    res = await db.execute(query)
    users = res.scalars().all()

    # Precalculate summary stats for each user (order counts, total spend, referral count)
    user_stats = []
    for u in users:
        orders_count = len(u.orders)
        approved_orders = [
            o
            for o in u.orders
            if o.status in [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]
        ]
        total_spend_irr = sum(o.total_amount_irr for o in approved_orders)

        user_stats.append(
            {
                "user": u,
                "orders_count": orders_count,
                "total_spend_irr": total_spend_irr,
                "referral_count": 0,
            }
        )

    return templates.TemplateResponse(
        request=request,
        name="users.html",
        context={
            "active_page": "users",
            "current_admin": admin,
            "users_data": user_stats,
            "total_users_count": total_users_count,
            "wholesale_count": wholesale_count,
            "visitor_count": visitor_count,
            "total_wallet_irr": total_wallet_irr,
            "total_loyalty_points": total_loyalty_points,
            "blocked_count": blocked_count,
            "q": q or "",
            "role": role or "",
            "status_filter": status_filter or "",
            "has_wallet": has_wallet or "",
        },
    )


@router.get("/users/export")
async def export_users_excel(
    q: Optional[str] = None,
    role: Optional[str] = None,
    status_filter: Optional[str] = None,
    has_wallet: Optional[str] = None,
    admin: AdminUser = Depends(require_permission("users")),
    db: AsyncSession = Depends(get_db),
):
    """Generate and download complete registered customers list in Excel format"""
    query = (
        select(User)
        .options(selectinload(User.orders), selectinload(User.wallet_transactions))
        .order_by(desc(User.id))
    )

    if q and q.strip():
        search_term = f"%{q.strip()}%"
        numeric_id = int(q.strip()) if q.strip().isdigit() else None
        conditions = [
            User.full_name.ilike(search_term),
            User.username.ilike(search_term),
            User.phone_number.ilike(search_term),
        ]
        if numeric_id is not None:
            conditions.append(User.telegram_id == numeric_id)
        query = query.where(or_(*conditions))

    valid_roles = [
        CustomerType.RETAIL.value,
        CustomerType.WHOLESALE.value,
        CustomerType.VISITOR.value,
        "RETAIL",
        "WHOLESALE",
        "VISITOR",
    ]
    if role and role in valid_roles:
        query = query.where(User.customer_type == role)

    if status_filter == "blocked":
        query = query.where(User.is_blocked.is_(True))
    elif status_filter == "active":
        query = query.where(User.is_blocked.is_(False))

    if has_wallet == "1":
        query = query.where(User.wallet_balance_irr > 0)

    query = query.execution_options(yield_per=1000)
    res = await db.stream_scalars(query)

    user_stats = []
    async for partition in res.partitions(100):
        for u in partition:
            orders_count = len(u.orders)
            approved_orders = [
                o
                for o in u.orders
                if o.status in [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]
            ]
            total_spend_irr = sum(o.total_amount_irr for o in approved_orders)
            user_stats.append(
                {
                    "user": u,
                    "orders_count": orders_count,
                    "total_spend_irr": total_spend_irr,
                    "referral_count": 0,
                }
            )

    excel_bytes = export_users_to_excel(user_stats)
    filename = f"users_report_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get("/api/users/{user_id}")
async def api_get_user_details(
    user_id: int,
    admin: AdminUser = Depends(require_permission("users")),
    db: AsyncSession = Depends(get_db),
):
    """Return comprehensive user details: orders, wallet history, referrals, contact info"""
    res = await db.execute(
        select(User)
        .options(
            selectinload(User.orders),
            selectinload(User.wallet_transactions),
            selectinload(User.referrer),
        )
        .where(User.id == user_id)
    )
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="کاربر یافت نشد")

    # Fetch referrals
    ref_res = await db.execute(
        select(User)
        .options(selectinload(User.orders))
        .where(User.referrer_id == user.id)
        .order_by(desc(User.id))
    )
    referrals_list = ref_res.scalars().all()

    # Format orders
    orders_data = [
        {
            "id": o.id,
            "order_number": o.order_number,
            "total_amount_irr": o.total_amount_irr,
            "status": o.status,
            "status_title": OrderStatus(o.status).fa_title
            if o.status in OrderStatus._value2member_map_
            else o.status,
            "created_at": o.created_at.strftime("%Y/%m/%d %H:%M")
            if o.created_at
            else "-",
        }
        for o in sorted(user.orders, key=lambda x: x.id, reverse=True)
    ]

    # Format wallet transactions
    wallet_tx_data = [
        {
            "id": tx.id,
            "amount_irr": tx.amount_irr,
            "balance_after_irr": tx.balance_after_irr,
            "tx_type": tx.transaction_type,
            "tx_title": WalletTransactionType(tx.transaction_type).fa_title
            if tx.transaction_type in WalletTransactionType._value2member_map_
            else tx.transaction_type,
            "description": tx.description or "-",
            "created_at": tx.created_at.strftime("%Y/%m/%d %H:%M")
            if tx.created_at
            else "-",
        }
        for tx in sorted(user.wallet_transactions, key=lambda x: x.id, reverse=True)
    ]

    # Format referrals
    referrals_data = [
        {
            "id": r.id,
            "telegram_id": r.telegram_id,
            "full_name": r.full_name or "بدون نام",
            "username": f"@{r.username}" if r.username else "-",
            "orders_count": len(r.orders),
            "created_at": r.created_at.strftime("%Y/%m/%d") if r.created_at else "-",
        }
        for r in referrals_list
    ]

    return JSONResponse(
        {
            "success": True,
            "user": {
                "id": user.id,
                "telegram_id": user.telegram_id,
                "username": user.username,
                "full_name": user.full_name or "بدون نام",
                "phone_number": user.phone_number or "-",
                "address": user.address or "-",
                "postal_code": user.postal_code or "-",
                "preferred_currency": user.preferred_currency or "IRT",
                "wallet_balance_irr": user.wallet_balance_irr,
                "loyalty_points": user.loyalty_points or 0,
                "customer_type": user.customer_type,
                "is_blocked": user.is_blocked,
                "referral_code": user.referral_code or "-",
                "referrer": {
                    "id": user.referrer.id,
                    "full_name": user.referrer.full_name or "بدون نام",
                    "username": user.referrer.username,
                }
                if user.referrer
                else None,
                "created_at": user.created_at.strftime("%Y/%m/%d %H:%M")
                if user.created_at
                else "-",
            },
            "orders": orders_data,
            "wallet_transactions": wallet_tx_data,
            "referrals": referrals_data,
        }
    )


@router.post("/api/users/{user_id}/wallet")
async def api_adjust_user_wallet(
    user_id: int,
    payload: WalletAdjustRequest,
    admin: AdminUser = Depends(require_permission("users")),
    db: AsyncSession = Depends(get_db),
):
    """Adjust user wallet balance (deposit or withdraw) with transaction record"""
    if payload.amount <= 0:
        raise HTTPException(status_code=400, detail="مبلغ باید بزرگتر از صفر باشد")

    res = await db.execute(select(User).where(User.id == user_id))
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="کاربر یافت نشد")

    current_bal = user.wallet_balance_irr or 0
    action = payload.action.lower()
    if action == "deposit":
        user.wallet_balance_irr = current_bal + payload.amount
        tx_type = WalletTransactionType.DEPOSIT.value
        amount_signed = payload.amount
        default_desc = f"شارژ دستی توسط ادمین ({admin})"
    elif action == "withdraw":
        if current_bal < payload.amount:
            raise HTTPException(
                status_code=400,
                detail="موجودی کیف پول کاربر کمتر از مبلغ کسر درخواستی است",
            )
        user.wallet_balance_irr = current_bal - payload.amount
        tx_type = WalletTransactionType.WITHDRAW.value
        amount_signed = -payload.amount
        default_desc = f"کسر موجودی توسط ادمین ({admin})"
    else:
        raise HTTPException(
            status_code=400, detail="نوع عملیات نامعتبر است (deposit یا withdraw)"
        )

    desc_text = (
        payload.description.strip()
        if payload.description and payload.description.strip()
        else default_desc
    )

    tx = WalletTransaction(
        user_id=user.id,
        amount_irr=amount_signed,
        balance_after_irr=user.wallet_balance_irr,
        transaction_type=tx_type,
        description=desc_text,
    )
    db.add(tx)
    await db.commit()

    # Notify user via Telegram bot if available
    try:
        if user.telegram_id:
            safe_desc = html.escape(desc_text)
            if action == "deposit":
                msg = (
                    f"🎉 <b>کیف پول شما شارژ شد!</b>\n\n"
                    f"💰 مبلغ: <b>{payload.amount:,.0f} تومان</b>\n"
                    f"📝 توضیح: {safe_desc}\n"
                    f"💳 موجودی جدید: <b>{user.wallet_balance_irr:,.0f} تومان</b>\n\n"
                    f"اکنون می‌توانید با موجودی کیف پول خود از فروشگاه خرید کنید."
                )
            else:
                msg = (
                    f"ℹ️ <b>کسر از موجودی کیف پول</b>\n\n"
                    f"🔻 مبلغ: <b>{payload.amount:,.0f} تومان</b>\n"
                    f"📝 علت: {safe_desc}\n"
                    f"💳 موجودی فعلی: <b>{user.wallet_balance_irr:,.0f} تومان</b>"
                )
            await bot.send_message(
                chat_id=user.telegram_id, text=msg, parse_mode="HTML"
            )
    except Exception as e:
        logger.warning(
            f"Could not send Telegram wallet notification to user {user.telegram_id}: {e}"
        )

    return JSONResponse(
        {
            "success": True,
            "message": f"عملیات {action} با موفقیت انجام شد.",
            "new_balance": user.wallet_balance_irr,
            "formatted_balance": f"{user.wallet_balance_irr:,.0f} تومان",
        }
    )


@router.post("/api/users/{user_id}/adjust-points")
async def api_adjust_user_points(
    user_id: int,
    payload: PointsAdjustRequest,
    admin: AdminUser = Depends(require_permission("users")),
    db: AsyncSession = Depends(get_db),
):
    """Adjust user loyalty points (add or deduct) with optional Telegram notification"""
    if payload.points <= 0:
        raise HTTPException(
            status_code=400, detail="تعداد امتیاز باید بزرگتر از صفر باشد"
        )

    res = await db.execute(select(User).where(User.id == user_id))
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="کاربر یافت نشد")

    current_points = user.loyalty_points or 0
    action = payload.action.lower()
    desc_text = (
        payload.description.strip()
        if payload.description and payload.description.strip()
        else ""
    )

    if action == "add":
        user.loyalty_points = current_points + payload.points
        msg_action = f"افزایش {payload.points} امتیاز وفاداری"
    elif action == "deduct":
        if current_points < payload.points:
            raise HTTPException(
                status_code=400,
                detail=f"موجودی امتیاز کاربر ({current_points}) کمتر از تعداد کسر درخواستی است",
            )
        user.loyalty_points = current_points - payload.points
        msg_action = f"کسر {payload.points} امتیاز وفاداری"
    else:
        raise HTTPException(
            status_code=400, detail="نوع عملیات نامعتبر است (add یا deduct)"
        )

    await db.commit()
    await db.refresh(user)

    # Optional Telegram notification to customer
    if payload.notify_user and user.telegram_id:
        try:
            safe_desc = html.escape(desc_text) if desc_text else ""
            if action == "add":
                msg = (
                    f"🎉 <b>امتیاز وفاداری جدید برای شما ثبت شد!</b>\n\n"
                    f"⭐ امتیاز افزوده شده: <b>+{payload.points} امتیاز</b>\n"
                    f"{f'📝 علت: {safe_desc}' if safe_desc else ''}\n"
                    f"🌟 مجموع امتیازات شما: <b>{user.loyalty_points} امتیاز</b>\n\n"
                    f"می‌توانید در مینی‌اپ فروشگاه، این امتیاز را به شارژ کیف پول تبدیل نمایید."
                )
            else:
                msg = (
                    f"ℹ️ <b>کسر از امتیازات وفاداری</b>\n\n"
                    f"🔻 امتیاز کسر شده: <b>-{payload.points} امتیاز</b>\n"
                    f"{f'📝 علت: {safe_desc}' if safe_desc else ''}\n"
                    f"🌟 موجودی فعلی امتیازات: <b>{user.loyalty_points} امتیاز</b>"
                )
            await bot.send_message(
                chat_id=user.telegram_id, text=msg, parse_mode="HTML"
            )
        except Exception as e:
            logger.warning(
                f"Could not send loyalty points notification to user {user.id}: {e}"
            )

    return JSONResponse(
        {
            "success": True,
            "message": f"{msg_action} با موفقیت ثبت شد.",
            "new_points": user.loyalty_points,
            "loyalty_points": user.loyalty_points,
            "formatted_points": f"{user.loyalty_points:,} امتیاز",
        }
    )


@router.post("/api/users/{user_id}/role")
async def api_update_user_role(
    user_id: int,
    payload: RoleUpdateRequest,
    admin: AdminUser = Depends(require_permission("users")),
    db: AsyncSession = Depends(get_db),
):
    """Change customer type between RETAIL and WHOLESALE"""
    valid_roles = [
        CustomerType.RETAIL.value,
        CustomerType.WHOLESALE.value,
        CustomerType.VISITOR.value,
        "RETAIL",
        "WHOLESALE",
        "VISITOR",
    ]
    if payload.role not in valid_roles:
        raise HTTPException(status_code=400, detail="نوع مشتری نامعتبر است")

    res = await db.execute(select(User).where(User.id == user_id))
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="کاربر یافت نشد")

    user.customer_type = payload.role
    await db.commit()

    # Notify user via Telegram bot
    try:
        if user.telegram_id:
            if payload.role == CustomerType.VISITOR.value or payload.role == "VISITOR":
                msg = (
                    "🌟 <b>ارتقای حساب کاربری به ویزیتور / بازاریاب</b>\n\n"
                    "همکار گرامی، سطح دسترسی شما به <b>ویزیتور</b> ارتقا یافت.\n"
                    "از این پس قیمت‌های ویژه ویزیتوری برای شما محاسبه خواهد شد و از خریدهای تمام زیرمجموعه‌های خود امتیاز کسب می‌فرمایید."
                )
            elif (
                payload.role == CustomerType.WHOLESALE.value
                or payload.role == "WHOLESALE"
            ):
                msg = (
                    "🌟 <b>ارتقای حساب کاربری به همکار / عمده‌فروش</b>\n\n"
                    "همکار گرامی، سطح دسترسی شما به <b>عمده‌فروش</b> ارتقا یافت.\n"
                    "از این پس تمام قیمت‌ها در ربات و مینی‌اپ با نرخ ویژه عمده‌فروشی محاسبه خواهند شد."
                )
            else:
                msg = (
                    "ℹ️ <b>تغییر سطح حساب کاربری</b>\n\n"
                    "سطح حساب کاربری شما به <b>مشتری عادی</b> تغییر یافت."
                )
            await bot.send_message(
                chat_id=user.telegram_id, text=msg, parse_mode="HTML"
            )
    except Exception as e:
        logger.warning(
            f"Could not send Telegram role notification to user {user.telegram_id}: {e}"
        )

    return JSONResponse(
        {
            "success": True,
            "message": f"سطح مشتری به {payload.role} تغییر یافت.",
            "role": user.customer_type,
        }
    )


@router.post("/api/users/{user_id}/toggle-block")
async def api_toggle_user_block(
    user_id: int,
    admin: AdminUser = Depends(require_permission("users")),
    db: AsyncSession = Depends(get_db),
):
    """Toggle blocked status of user"""
    res = await db.execute(select(User).where(User.id == user_id))
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="کاربر یافت نشد")

    user.is_blocked = not user.is_blocked
    await db.commit()

    return JSONResponse(
        {
            "success": True,
            "is_blocked": user.is_blocked,
            "message": "کاربر مسدود شد" if user.is_blocked else "مسدودیت کاربر لغو شد",
        }
    )


@router.post("/api/users/{user_id}/send-message")
async def api_send_user_message(
    user_id: int,
    payload: DirectMessageRequest,
    admin: AdminUser = Depends(require_permission("users")),
    db: AsyncSession = Depends(get_db),
):
    """Send direct Telegram message to customer via the store bot"""
    if not payload.message or not payload.message.strip():
        raise HTTPException(status_code=400, detail="متن پیام نمی‌تواند خالی باشد")

    res = await db.execute(select(User).where(User.id == user_id))
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="کاربر یافت نشد")

    if not user.telegram_id:
        raise HTTPException(status_code=400, detail="کاربر فاقد شناسه تلگرام است")

    text_to_send = (
        f"📩 <b>پیام از طرف مدیریت فروشگاه:</b>\n\n"
        f"{payload.message.strip()}\n\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"در صورت نیاز می‌توانید با بخش پشتیبانی در ارتباط باشید."
    )

    try:
        await bot.send_message(
            chat_id=user.telegram_id, text=text_to_send, parse_mode="HTML"
        )
        return JSONResponse(
            {"success": True, "message": "پیام با موفقیت به تلگرام کاربر ارسال شد."}
        )
    except Exception as e:
        logger.warning(f"Failed to send direct message to user {user.telegram_id}: {e}")
        return JSONResponse(
            {
                "success": False,
                "detail": f"ارسال پیام ناموفق بود (احتمالاً کاربر ربات را بلاک کرده یا توکن ربات فعال نیست): {str(e)}",
            },
            status_code=400,
        )
