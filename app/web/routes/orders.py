from datetime import datetime
from fastapi import APIRouter, Request, Depends, Body, status, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.future import select
from sqlalchemy import desc
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from pathlib import Path
from typing import Optional

from app.database import get_db
from app.models.order import Order, OrderStatus
from app.web.auth import require_admin
from app.bot.bot_instance import bot
from app.services.inventory import deduct_order_inventory
from app.services.reporting import update_receipt_status_in_group, send_low_stock_alert, send_active_order_card

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()

@router.get("/orders", response_class=HTMLResponse)
async def orders_list(
    request: Request,
    status: Optional[str] = None,
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    query = select(Order).options(
        selectinload(Order.items),
        selectinload(Order.user),
        selectinload(Order.bank_card)
    ).order_by(desc(Order.created_at))

    if status:
        query = query.where(Order.status == status)

    res = await db.execute(query)
    orders = res.scalars().all()

    return templates.TemplateResponse(
        request=request,
        name="orders.html",
        context={
            "active_page": "orders",
            "orders": orders,
            "current_filter": status or "",
        }
    )

@router.post("/api/orders/{order_id}/approve")
async def api_approve_order(
    order_id: int,
    admin: str = Depends(require_admin),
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

    order.status = OrderStatus.APPROVED.value
    order.approved_by = f"وب‌پنل ({admin})"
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
            admin_name=f"وب‌پنل ({admin})"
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
    admin: str = Depends(require_admin),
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

    order.status = OrderStatus.REJECTED.value
    order.approved_by = f"وب‌پنل ({admin})"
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
            admin_name=f"وب‌پنل ({admin})",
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
    admin: str = Depends(require_admin),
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
