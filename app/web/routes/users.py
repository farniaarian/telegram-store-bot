import logging
import html
from datetime import datetime
from pathlib import Path
from typing import Optional, List
from pydantic import BaseModel

from fastapi import APIRouter, Request, Depends, HTTPException, status
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.future import select
from sqlalchemy import func, desc, or_
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User, CustomerType
from app.models.order import Order, OrderStatus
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
    action: str # "deposit" or "withdraw"
    amount: int # Amount in Tomans
    description: Optional[str] = None

class PointsAdjustRequest(BaseModel):
    action: str # "add" or "deduct"
    points: int
    description: Optional[str] = None
    notify_user: bool = True

class RoleUpdateRequest(BaseModel):
    role: str # "RETAIL", "WHOLESALE", or "VISITOR"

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
    db: AsyncSession = Depends(get_db)
):
    """Admin Users Management List page with search and filters"""
    # 1. Summary Metrics
    total_users_res = await db.execute(select(func.count(User.id)))
    total_users_count = total_users_res.scalar() or 0

    wholesale_res = await db.execute(select(func.count(User.id)).where(User.customer_type == CustomerType.WHOLESALE.value))
    wholesale_count = wholesale_res.scalar() or 0

    visitor_res = await db.execute(select(func.count(User.id)).where(User.customer_type == CustomerType.VISITOR.value))
    visitor_count = visitor_res.scalar() or 0

    wallet_sum_res = await db.execute(select(func.coalesce(func.sum(User.wallet_balance_irr), 0)))
    total_wallet_irr = wallet_sum_res.scalar() or 0

    points_sum_res = await db.execute(select(func.coalesce(func.sum(User.loyalty_points), 0)))
    total_loyalty_points = points_sum_res.scalar() or 0

    blocked_res = await db.execute(select(func.count(User.id)).where(User.is_blocked.is_(True)))
    blocked_count = blocked_res.scalar() or 0

    # 2. Main Query
    query = (
        select(User)
        .options(
            selectinload(User.orders),
            selectinload(User.wallet_transactions)
        )
        .order_by(desc(User.id))
    )

    if q and q.strip():
        search_term = f"%{q.strip()}%"
        # Check if search term is numeric for telegram_id matching
        numeric_id = int(q.strip()) if q.strip().isdigit() else None
        conditions = [
            User.full_name.ilike(search_term),
            User.username.ilike(search_term),
            User.phone_number.ilike(search_term)
        ]
        if numeric_id is not None:
            conditions.append(User.telegram_id == numeric_id)
        query = query.where(or_(*conditions))

    valid_roles = [CustomerType.RETAIL.value, CustomerType.WHOLESALE.value, CustomerType.VISITOR.value, "RETAIL", "WHOLESALE", "VISITOR"]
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
        approved_orders = [o for o in u.orders if o.status in [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]]
        total_spend_irr = sum(o.total_amount_irr for o in approved_orders)
        
        user_stats.append({
            "user": u,
            "orders_count": orders_count,
            "total_spend_irr": total_spend_irr,
            "referral_count": 0
        })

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
            "has_wallet": has_wallet or ""
        }
    )

@router.get("/users/export")
async def export_users_excel(
    q: Optional[str] = None,
    role: Optional[str] = None,
    status_filter: Optional[str] = None,
    has_wallet: Optional[str] = None,
    admin: AdminUser = Depends(require_permission("users")),
    db: AsyncSession = Depends(get_db)
):
    """Generate and download complete registered customers list in Excel format"""
    query = (
        select(User)
        .options(
            selectinload(User.orders),
            selectinload(User.wallet_transactions)
        )
        .order_by(desc(User.id))
    )

    if q and q.strip():
        search_term = f"%{q.strip()}%"
        numeric_id = int(q.strip()) if q.strip().isdigit() else None
        conditions = [
            User.full_name.ilike(search_term),
            User.username.ilike(search_term),
            User.phone_number.ilike(search_term)
        ]
        if numeric_id is not None:
            conditions.append(User.telegram_id == numeric_id)
        query = query.where(or_(*conditions))

    valid_roles = [CustomerType.RETAIL.value, CustomerType.WHOLESALE.value, CustomerType.VISITOR.value, "RETAIL", "WHOLESALE", "VISITOR"]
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
            approved_orders = [o for o in u.orders if o.status in [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]]
            total_spend_irr = sum(o.total_amount_irr for o in approved_orders)
            user_stats.append({
                "user": u,
                "orders_count": orders_count,
                "total_spend_irr": total_spend_irr,
                "referral_count": 0
            })

    excel_bytes = export_users_to_excel(user_stats)
    filename = f"users_report_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

@router.get("/api/users/{user_id}")
async def api_get_user_details(
    user_id: int,
    admin: AdminUser = Depends(require_permission("users")),
    db: AsyncSession = Depends(get_db)
):
    """Return comprehensive user details: orders, wallet history, referrals, contact info"""
    res = await db.execute(
        select(User)
        .options(
            selectinload(User.orders),
            selectinload(User.wallet_transactions),
            selectinload(User.referrer)
        )
        .where(User.id == user_id)
    )
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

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
            "status_title": OrderStatus(o.status).en_title if o.status in OrderStatus._value2member_map_ else o.status,
            "created_at": o.created_at.strftime("%Y/%m/%d %H:%M") if o.created_at else "-"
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
            "tx_title": WalletTransactionType(tx.transaction_type).en_title if tx.transaction_type in WalletTransactionType._value2member_map_ else tx.transaction_type,
            "description": tx.description or "-",
            "created_at": tx.created_at.strftime("%Y/%m/%d %H:%M") if tx.created_at else "-"
        }
        for tx in sorted(user.wallet_transactions, key=lambda x: x.id, reverse=True)
    ]

    # Format referrals
    referrals_data = [
        {
            "id": r.id,
            "telegram_id": r.telegram_id,
            "full_name": r.full_name or "Anonymous",
            "username": f"@{r.username}" if r.username else "-",
            "orders_count": len(r.orders),
            "created_at": r.created_at.strftime("%Y/%m/%d") if r.created_at else "-"
        }
        for r in referrals_list
    ]

    return JSONResponse({
        "success": True,
        "user": {
            "id": user.id,
            "telegram_id": user.telegram_id,
            "username": user.username,
            "full_name": user.full_name or "Anonymous",
            "phone_number": user.phone_number or "-",
            "address": user.address or "-",
            "postal_code": user.postal_code or "-",
            "preferred_currency": user.preferred_currency or "USD",
            "wallet_balance_irr": user.wallet_balance_irr,
            "loyalty_points": user.loyalty_points or 0,
            "customer_type": user.customer_type,
            "is_blocked": user.is_blocked,
            "referral_code": user.referral_code or "-",
            "referrer": {
                "id": user.referrer.id,
                "full_name": user.referrer.full_name or "Anonymous",
                "username": user.referrer.username
            } if user.referrer else None,
            "created_at": user.created_at.strftime("%Y/%m/%d %H:%M") if user.created_at else "-"
        },
        "orders": orders_data,
        "wallet_transactions": wallet_tx_data,
        "referrals": referrals_data
    })

@router.post("/api/users/{user_id}/wallet")
async def api_adjust_user_wallet(
    user_id: int,
    payload: WalletAdjustRequest,
    admin: AdminUser = Depends(require_permission("users")),
    db: AsyncSession = Depends(get_db)
):
    """Adjust user wallet balance (deposit or withdraw) with transaction record"""
    if payload.amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be greater than zero")

    res = await db.execute(select(User).where(User.id == user_id))
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    current_bal = user.wallet_balance_irr or 0
    action = payload.action.lower()
    if action == "deposit":
        user.wallet_balance_irr = current_bal + payload.amount
        tx_type = WalletTransactionType.DEPOSIT.value
        amount_signed = payload.amount
        default_desc = f"Manual deposit by admin ({admin})"
    elif action == "withdraw":
        if current_bal < payload.amount:
            raise HTTPException(status_code=400, detail="Insufficient user wallet balance for deduction")
        user.wallet_balance_irr = current_bal - payload.amount
        tx_type = WalletTransactionType.WITHDRAW.value
        amount_signed = -payload.amount
        default_desc = f"Manual deduction by admin ({admin})"
    else:
        raise HTTPException(status_code=400, detail="Invalid operation type (deposit or withdraw)")

    desc_text = payload.description.strip() if payload.description and payload.description.strip() else default_desc

    tx = WalletTransaction(
        user_id=user.id,
        amount_irr=amount_signed,
        balance_after_irr=user.wallet_balance_irr,
        transaction_type=tx_type,
        description=desc_text
    )
    db.add(tx)
    await db.commit()

    # Notify user via Telegram bot if available
    try:
        if user.telegram_id:
            safe_desc = html.escape(desc_text)
            if action == "deposit":
                msg = (
                    f"🎉 <b>Your wallet has been credited!</b>\n\n"
                    f"💰 Amount: <b>${payload.amount:,.2f}</b>\n"
                    f"📝 Note: {safe_desc}\n"
                    f"💳 New Balance: <b>${user.wallet_balance_irr:,.2f}</b>\n\n"
                    f"You can now use your wallet balance to shop on the store."
                )
            else:
                msg = (
                    f"ℹ️ <b>Wallet deduction notice</b>\n\n"
                    f"🔻 Amount: <b>-${payload.amount:,.2f}</b>\n"
                    f"📝 Reason: {safe_desc}\n"
                    f"💳 Current Balance: <b>${user.wallet_balance_irr:,.2f}</b>"
                )
            await bot.send_message(chat_id=user.telegram_id, text=msg, parse_mode="HTML")
    except Exception as e:
        logger.warning(f"Could not send Telegram wallet notification to user {user.telegram_id}: {e}")

    return JSONResponse({
        "success": True,
        "message": f"Wallet {action} completed successfully.",
        "new_balance": user.wallet_balance_irr,
        "formatted_balance": f"${user.wallet_balance_irr:,.2f}"
    })

@router.post("/api/users/{user_id}/adjust-points")
async def api_adjust_user_points(
    user_id: int,
    payload: PointsAdjustRequest,
    admin: AdminUser = Depends(require_permission("users")),
    db: AsyncSession = Depends(get_db)
):
    """Adjust user loyalty points (add or deduct) with optional Telegram notification"""
    if payload.points <= 0:
        raise HTTPException(status_code=400, detail="Points must be greater than zero")

    res = await db.execute(select(User).where(User.id == user_id))
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    current_points = user.loyalty_points or 0
    action = payload.action.lower()
    desc_text = payload.description.strip() if payload.description and payload.description.strip() else ""

    if action == "add":
        user.loyalty_points = current_points + payload.points
        msg_action = f"Added {payload.points} loyalty points"
    elif action == "deduct":
        if current_points < payload.points:
            raise HTTPException(status_code=400, detail=f"User points balance ({current_points}) is less than the requested deduction")
        user.loyalty_points = current_points - payload.points
        msg_action = f"Deducted {payload.points} loyalty points"
    else:
        raise HTTPException(status_code=400, detail="Invalid operation type (add or deduct)")

    await db.commit()
    await db.refresh(user)

    # Optional Telegram notification to customer
    if payload.notify_user and user.telegram_id:
        try:
            safe_desc = html.escape(desc_text) if desc_text else ""
            if action == "add":
                msg = (
                    f"🎉 <b>Loyalty points credited!</b>\n\n"
                    f"⭐ Added: <b>+{payload.points} points</b>\n"
                    f"{f'📝 Reason: {safe_desc}' if safe_desc else ''}\n"
                    f"🌟 Total Points: <b>{user.loyalty_points} points</b>\n\n"
                    f"You can convert your loyalty points into wallet balance in the Mini App."
                )
            else:
                msg = (
                    f"ℹ️ <b>Loyalty points deduction</b>\n\n"
                    f"🔻 Deducted: <b>-{payload.points} points</b>\n"
                    f"{f'📝 Reason: {safe_desc}' if safe_desc else ''}\n"
                    f"🌟 Current Points: <b>{user.loyalty_points} points</b>"
                )
            await bot.send_message(chat_id=user.telegram_id, text=msg, parse_mode="HTML")
        except Exception as e:
            logger.warning(f"Could not send loyalty points notification to user {user.id}: {e}")

    return JSONResponse({
        "success": True,
        "message": f"{msg_action} successfully.",
        "new_points": user.loyalty_points,
        "loyalty_points": user.loyalty_points,
        "formatted_points": f"{user.loyalty_points:,} pts"
    })

@router.post("/api/users/{user_id}/role")
async def api_update_user_role(
    user_id: int,
    payload: RoleUpdateRequest,
    admin: AdminUser = Depends(require_permission("users")),
    db: AsyncSession = Depends(get_db)
):
    """Change customer type between RETAIL and WHOLESALE"""
    valid_roles = [CustomerType.RETAIL.value, CustomerType.WHOLESALE.value, CustomerType.VISITOR.value, "RETAIL", "WHOLESALE", "VISITOR"]
    if payload.role not in valid_roles:
        raise HTTPException(status_code=400, detail="Invalid customer role")

    res = await db.execute(select(User).where(User.id == user_id))
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    user.customer_type = payload.role
    await db.commit()

    # Notify user via Telegram bot
    try:
        if user.telegram_id:
            if payload.role == CustomerType.VISITOR.value or payload.role == "VISITOR":
                msg = (
                    f"🌟 <b>Account Upgraded to Affiliate / Marketer</b>\n\n"
                    f"Dear partner, your account level has been upgraded to <b>Affiliate</b>.\n"
                    f"You now receive special affiliate commissions and partner pricing."
                )
            elif payload.role == CustomerType.WHOLESALE.value or payload.role == "WHOLESALE":
                msg = (
                    f"🌟 <b>Account Upgraded to Wholesale Partner</b>\n\n"
                    f"Dear customer, your account level has been upgraded to <b>Wholesale</b>.\n"
                    f"All wholesale tier prices and discounts are now unlocked for your account."
                )
            else:
                msg = (
                    f"ℹ️ <b>Account Tier Updated</b>\n\n"
                    f"Your account level has been set to <b>Retail Customer</b>."
                )
            await bot.send_message(chat_id=user.telegram_id, text=msg, parse_mode="HTML")
    except Exception as e:
        logger.warning(f"Could not send Telegram role notification to user {user.telegram_id}: {e}")

    return JSONResponse({
        "success": True,
        "message": f"Customer role updated to {payload.role}.",
        "role": user.customer_type
    })

@router.post("/api/users/{user_id}/toggle-block")
async def api_toggle_user_block(
    user_id: int,
    admin: AdminUser = Depends(require_permission("users")),
    db: AsyncSession = Depends(get_db)
):
    """Toggle blocked status of user"""
    res = await db.execute(select(User).where(User.id == user_id))
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    user.is_blocked = not user.is_blocked
    await db.commit()

    return JSONResponse({
        "success": True,
        "is_blocked": user.is_blocked,
        "message": "User has been blocked" if user.is_blocked else "User has been unblocked"
    })

@router.post("/api/users/{user_id}/send-message")
async def api_send_user_message(
    user_id: int,
    payload: DirectMessageRequest,
    admin: AdminUser = Depends(require_permission("users")),
    db: AsyncSession = Depends(get_db)
):
    """Send direct Telegram message to customer via the store bot"""
    if not payload.message or not payload.message.strip():
        raise HTTPException(status_code=400, detail="Message text cannot be empty")

    res = await db.execute(select(User).where(User.id == user_id))
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if not user.telegram_id:
        raise HTTPException(status_code=400, detail="User does not have a linked Telegram account")

    text_to_send = (
        f"📩 <b>Message from Store Support:</b>\n\n"
        f"{payload.message.strip()}\n\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"If you have any questions, you can reply directly or contact support."
    )

    try:
        await bot.send_message(chat_id=user.telegram_id, text=text_to_send, parse_mode="HTML")
        return JSONResponse({
            "success": True,
            "message": "Message sent successfully to the user's Telegram."
        })
    except Exception as e:
        logger.warning(f"Failed to send direct message to user {user.telegram_id}: {e}")
        return JSONResponse({
            "success": False,
            "detail": f"Failed to deliver message (user may have blocked the bot): {str(e)}"
        }, status_code=400)
