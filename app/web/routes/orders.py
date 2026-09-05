from datetime import datetime
from fastapi import APIRouter, Request, Depends, Body, status, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy.future import select
from sqlalchemy import desc, func
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from pathlib import Path
from typing import Optional

from app.database import get_db
from app.models.order import Order, OrderStatus
from app.web.auth import require_permission
from app.models.admin_user import AdminUser
from app.bot.bot_instance import bot
from app.services.inventory import deduct_order_inventory
from app.services.reporting import update_receipt_status_in_group, send_low_stock_alert, send_active_order_card

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()

class OrderEditRequest(BaseModel):
    status: str
    tracking_code: Optional[str] = None
    admin_note: Optional[str] = None
    notify_customer: bool = True

@router.get("/orders", response_class=HTMLResponse)
async def orders_list(
    request: Request,
    status: Optional[str] = None,
    admin: AdminUser = Depends(require_permission("orders")),
    db: AsyncSession = Depends(get_db)
):
    query = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.user),
        selectinload(Order.bank_card)
    ).order_by(desc(Order.created_at))

    if status and status in OrderStatus.__members__:
        query = query.where(Order.status == status)

    res = await db.execute(query)
    orders = res.scalars().all()

    # Calculate count of orders per status for badges in tabs
    counts_res = await db.execute(
        select(Order.status, func.count(Order.id)).group_by(Order.status)
    )
    status_counts_raw = dict(counts_res.all())

    total_count_res = await db.execute(select(func.count(Order.id)))
    total_count = total_count_res.scalar() or 0

    counts = {
        "all": total_count,
        "PENDING_PAYMENT": status_counts_raw.get(OrderStatus.PENDING_PAYMENT.value, 0),
        "PENDING_APPROVAL": status_counts_raw.get(OrderStatus.PENDING_APPROVAL.value, 0),
        "APPROVED": status_counts_raw.get(OrderStatus.APPROVED.value, 0),
        "SHIPPED": status_counts_raw.get(OrderStatus.SHIPPED.value, 0),
        "REJECTED": status_counts_raw.get(OrderStatus.REJECTED.value, 0),
        "CANCELLED": status_counts_raw.get(OrderStatus.CANCELLED.value, 0),
    }

    return templates.TemplateResponse(
        request=request,
        name="orders.html",
        context={
            "active_page": "orders",
            "current_admin": admin,
            "orders": orders,
            "current_filter": status or "",
            "counts": counts,
        }
    )

@router.post("/api/orders/{order_id}/edit")
async def api_edit_order(
    order_id: int,
    payload: OrderEditRequest,
    admin: AdminUser = Depends(require_permission("orders_edit_shipping")),
    db: AsyncSession = Depends(get_db)
):
    """Admin manual update of order status, tracking code, and customer notification"""
    if payload.status not in OrderStatus.__members__:
        raise HTTPException(status_code=400, detail=f"وضعیت نامعتبر است: {payload.status}")

    res = await db.execute(
        select(Order)
        .options(
            selectinload(Order.items),
            selectinload(Order.user),
            selectinload(Order.bank_card)
        )
        .where(Order.id == order_id)
    )
    order = res.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="سفارش مورد نظر یافت نشد")

    old_status = order.status
    new_status = payload.status
    order.status = new_status

    # Tracking code update
    if payload.tracking_code is not None:
        clean_code = payload.tracking_code.strip()
        order.tracking_code = clean_code if clean_code else None

    # Status specific actions
    if new_status == OrderStatus.APPROVED.value:
        if not order.approved_at:
            order.approved_at = datetime.utcnow()
        order.approved_by = f"وب‌پنل ({admin})"

        # Deduct inventory if not previously approved
        if old_status in [OrderStatus.PENDING_PAYMENT.value, OrderStatus.PENDING_APPROVAL.value]:
            try:
                low_stock_prods = await deduct_order_inventory(db, order.id)
                for p in low_stock_prods:
                    try:
                        await send_low_stock_alert(bot, db, p)
                    except Exception:
                        pass
            except Exception:
                pass

        # Send active order card to Supergroup
        try:
            await send_active_order_card(bot, db, order.id)
        except Exception:
            pass

    elif new_status == OrderStatus.SHIPPED.value:
        if not order.shipped_at:
            order.shipped_at = datetime.utcnow()
        order.shipped_by = f"وب‌پنل ({admin})"

    elif new_status == OrderStatus.REJECTED.value:
        if payload.admin_note:
            order.reject_reason = payload.admin_note

    elif new_status == OrderStatus.CANCELLED.value:
        if payload.admin_note:
            order.reject_reason = payload.admin_note

    await db.commit()

    # Sync order status to WooCommerce
    try:
        from app.services.woocommerce import update_wc_order_status
        await update_wc_order_status(db, order.id, new_status)
    except Exception:
        pass

    # Update Supergroup topic
    try:
        await update_receipt_status_in_group(
            bot=bot,
            session=db,
            order=order,
            new_status=OrderStatus(new_status),
            admin_name=f"وب‌پنل ({admin})",
            reason=payload.admin_note
        )
    except Exception:
        pass

    # Notify Customer in Telegram
    if payload.notify_customer and order.user and order.user.telegram_id:
        try:
            tg_msg = ""
            if new_status == OrderStatus.APPROVED.value:
                tg_msg = (
                    f"🎉 <b>سفارش شما تایید شد!</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"🔖 <b>شماره سفارش:</b> <code>{order.order_number}</code>\n"
                    f"💰 <b>مبلغ:</b> {order.total_amount_irr:,.0f} تومان\n\n"
                    f"سفارش شما تایید گردید و مرسوله در حال آماده‌سازی و بسته‌بندی است. ✨"
                )
            elif new_status == OrderStatus.SHIPPED.value:
                post_link = f"\n🔗 <a href='https://tracking.post.ir/?id={order.tracking_code}'>رهگیری مرسوله در سامانه پست</a>" if order.tracking_code else ""
                tr_info = f"\n📮 <b>کد رهگیری پستی:</b> <code>{order.tracking_code}</code>{post_link}" if order.tracking_code else ""
                tg_msg = (
                    f"🚚 <b>سفارش شما تحویل پست / پیک گردید!</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"🔖 <b>شماره سفارش:</b> <code>{order.order_number}</code>"
                    f"{tr_info}\n\n"
                    f"مرسوله به مقصد آدرس شما ارسال شد. با تشکر از خرید شما! 🌹"
                )
            elif new_status == OrderStatus.REJECTED.value:
                reason_txt = f"\nعلت: {payload.admin_note}" if payload.admin_note else ""
                tg_msg = (
                    f"❌ <b>عدم تایید فیش / سفارش</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"🔖 <b>شماره سفارش:</b> <code>{order.order_number}</code>"
                    f"{reason_txt}\n\n"
                    f"در صورت نیاز لطفاً با پشتیبانی فروشگاه در ارتباط باشید."
                )
            elif new_status == OrderStatus.CANCELLED.value:
                reason_txt = f"\nعلت: {payload.admin_note}" if payload.admin_note else ""
                tg_msg = (
                    f"🚫 <b>سفارش شما لغو گردید</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"🔖 <b>شماره سفارش:</b> <code>{order.order_number}</code>"
                    f"{reason_txt}\n\n"
                    f"جهت هرگونه پیگیری می‌توانید با پشتیبانی هماهنگ فرمایید."
                )
            elif new_status == OrderStatus.PENDING_PAYMENT.value:
                tg_msg = (
                    f"⏳ <b>وضعیت سفارش: در انتظار پرداخت</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"🔖 <b>شماره سفارش:</b> <code>{order.order_number}</code>\n"
                    f"💰 <b>مبلغ قابل پرداخت:</b> {order.total_amount_irr:,.0f} تومان\n\n"
                    f"لطفاً پس از واریز، فیش خود را از طریق بخش پیگیری سفارشات ارسال فرمایید."
                )

            if tg_msg:
                await bot.send_message(chat_id=order.user.telegram_id, text=tg_msg, parse_mode="HTML")
        except Exception:
            pass

    return JSONResponse({
        "success": True,
        "message": f"وضعیت سفارش {order.order_number} با موفقیت به روزرسانی شد.",
        "status": order.status,
        "tracking_code": order.tracking_code
    })

@router.post("/api/orders/{order_id}/approve")
async def api_approve_order(
    order_id: int,
    admin: AdminUser = Depends(require_permission("receipts")),
    db: AsyncSession = Depends(get_db)
):
    res = await db.execute(
        select(Order)
        .options(selectinload(Order.user), selectinload(Order.bank_card))
        .where(Order.id == order_id)
    )
    order = res.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="سفارش یافت نشد")

    admin_display = admin.full_name or admin.username
    order.status = OrderStatus.APPROVED.value
    order.approved_by = f"وب‌پنل ({admin_display})"
    order.approved_at = datetime.utcnow()
    await db.commit()

    # Sync order status to WooCommerce
    try:
        from app.services.woocommerce import update_wc_order_status
        await update_wc_order_status(db, order.id, "APPROVED")
    except Exception:
        pass

    # Deduct stock
    low_stock_prods = await deduct_order_inventory(db, order.id)

    # Update Supergroup topic
    try:
        await update_receipt_status_in_group(
            bot=bot,
            session=db,
            order=order,
            new_status=OrderStatus.APPROVED,
            admin_name=f"وب‌پنل ({admin_display})"
        )
    except Exception:
        pass

    # Post to Active Orders topic for packing & shipping
    try:
        await send_active_order_card(bot, db, order.id)
    except Exception:
        pass

    # Low stock alerts in Supergroup
    for p in low_stock_prods:
        try:
            await send_low_stock_alert(bot, db, p)
        except Exception:
            pass

    # Notify Customer in Telegram
    if order.user and order.user.telegram_id:
        try:
            msg = (
                f"🎉 <b>سفارش شما تایید شد!</b>\n"
                f"━━━━━━━━━━━━━━━━━━━\n"
                f"🔖 <b>شماره سفارش:</b> <code>{order.order_number}</code>\n"
                f"💰 <b>مبلغ:</b> {order.total_amount_irr:,.0f} تومان\n\n"
                f"فیش واریزی شما تایید گردید و مرسوله در حال بسته‌بندی است. ✨"
            )
            await bot.send_message(chat_id=order.user.telegram_id, text=msg)
        except Exception:
            pass

    return JSONResponse({"success": True})

@router.post("/api/orders/{order_id}/reject")
async def api_reject_order(
    order_id: int,
    payload: dict = Body(...),
    admin: AdminUser = Depends(require_permission("receipts")),
    db: AsyncSession = Depends(get_db)
):
    reason = payload.get("reason", "فیش نامعتبر")
    res = await db.execute(
        select(Order)
        .options(selectinload(Order.user), selectinload(Order.bank_card))
        .where(Order.id == order_id)
    )
    order = res.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="سفارش یافت نشد")

    admin_display = admin.full_name or admin.username
    order.status = OrderStatus.REJECTED.value
    order.approved_by = f"وب‌پنل ({admin_display})"
    order.reject_reason = reason
    await db.commit()

    # Sync order status to WooCommerce
    try:
        from app.services.woocommerce import update_wc_order_status
        await update_wc_order_status(db, order.id, "REJECTED")
    except Exception:
        pass

    try:
        await update_receipt_status_in_group(
            bot=bot,
            session=db,
            order=order,
            new_status=OrderStatus.REJECTED,
            admin_name=f"وب‌پنل ({admin_display})",
            reason=reason
        )
    except Exception:
        pass

    # Notify Customer
    if order.user and order.user.telegram_id:
        try:
            msg = (
                f"❌ <b>عدم تایید فیش پرداختی</b>\n"
                f"━━━━━━━━━━━━━━━━━━━\n"
                f"سفارش شماره <code>{order.order_number}</code>\n"
                f"علت: {reason}\n\n"
                f"در صورت نیاز لطفاً با پشتیبانی در ارتباط باشید."
            )
            await bot.send_message(chat_id=order.user.telegram_id, text=msg)
        except Exception:
            pass

    return JSONResponse({"success": True})

@router.post("/orders/{order_id}/ship")
async def mark_order_shipped(
    order_id: int,
    admin: AdminUser = Depends(require_permission("orders_edit_shipping")),
    db: AsyncSession = Depends(get_db)
):
    order = await db.get(Order, order_id)
    if order:
        order.status = OrderStatus.SHIPPED.value
        await db.commit()

        # Sync order status to WooCommerce
        try:
            from app.services.woocommerce import update_wc_order_status
            await update_wc_order_status(db, order.id, "SHIPPED")
        except Exception:
            pass

        # Notify customer
        if order.user and order.user.telegram_id:
            try:
                msg = (
                    f"🚚 <b>سفارش شما تحویل پست گردید!</b>\n"
                    f"شماره سفارش: <code>{order.order_number}</code>\n"
                    f"مرسوله به مقصد آدرس شما ارسال شد. کد رهگیری پستی به زودی ارسال خواهد شد."
                )
                await bot.send_message(chat_id=order.user.telegram_id, text=msg)
            except Exception:
                pass

    return RedirectResponse("/admin/orders", status_code=status.HTTP_302_FOUND)
