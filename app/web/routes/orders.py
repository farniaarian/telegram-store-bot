from datetime import datetime, timezone
from fastapi import APIRouter, Request, Depends, Body, status, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, Response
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
from app.services.inventory import deduct_order_inventory, restore_order_inventory
from app.services.reporting import (
    update_receipt_status_in_group,
    send_low_stock_alert,
    send_active_order_card,
)
from app.services.order_followup import send_order_followup_to_customer
from app.services.excel_exporter import export_orders_to_excel
from app.services.gamification import (
    award_loyalty_points,
    refund_order_wallet_if_needed,
)

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()


class OrderEditRequest(BaseModel):
    status: str
    tracking_code: Optional[str] = None
    admin_note: Optional[str] = None
    notify_customer: bool = True
    total_amount_irr: Optional[int] = None


class DispatchTrackingRequest(BaseModel):
    delivery_type: str = "POST"
    tracking_code: Optional[str] = None
    courier_phone: Optional[str] = None
    courier_name: Optional[str] = None
    pickup_address: Optional[str] = None
    pickup_hours: Optional[str] = None
    shipping_note: Optional[str] = None
    new_status: str = "SHIPPED"
    notify_customer: bool = True


@router.get("/orders", response_class=HTMLResponse)
async def orders_list(
    request: Request,
    status: Optional[str] = None,
    admin: AdminUser = Depends(require_permission("orders")),
    db: AsyncSession = Depends(get_db),
):
    query = (
        select(Order)
        .options(
            selectinload(Order.items),
            selectinload(Order.user),
            selectinload(Order.bank_card),
        )
        .order_by(desc(Order.created_at))
    )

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
        "INQUIRY": status_counts_raw.get(OrderStatus.INQUIRY.value, 0),
        "PENDING_PAYMENT": status_counts_raw.get(OrderStatus.PENDING_PAYMENT.value, 0),
        "PENDING_APPROVAL": status_counts_raw.get(
            OrderStatus.PENDING_APPROVAL.value, 0
        ),
        "APPROVED": status_counts_raw.get(OrderStatus.APPROVED.value, 0),
        "PROCESSING": status_counts_raw.get(OrderStatus.PROCESSING.value, 0),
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
        },
    )


@router.get("/orders/export")
async def export_orders_excel(
    status: Optional[str] = None,
    admin: AdminUser = Depends(require_permission("orders")),
    db: AsyncSession = Depends(get_db),
):
    """Generate and download comprehensive orders list in Excel format"""
    query = (
        select(Order)
        .options(
            selectinload(Order.items),
            selectinload(Order.user),
            selectinload(Order.bank_card),
        )
        .order_by(desc(Order.created_at))
    )

    if status and status in OrderStatus.__members__:
        query = query.where(Order.status == status)

    # Prevent Memory Leak/OOM on large exports using yield_per and chunking
    query = query.execution_options(yield_per=1000)
    res = await db.stream_scalars(query)

    orders = []
    async for partition in res.partitions(100):
        orders.extend(partition)

    excel_bytes = export_orders_to_excel(orders)
    status_suffix = f"_{status.lower()}" if status else ""
    filename = (
        f"orders_report{status_suffix}_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    )
    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.post("/api/orders/{order_id}/edit")
async def api_edit_order(
    order_id: int,
    payload: OrderEditRequest,
    admin: AdminUser = Depends(require_permission("orders_edit_shipping")),
    db: AsyncSession = Depends(get_db),
):
    """Admin manual update of order status, tracking code, and customer notification"""
    if payload.status not in OrderStatus.__members__:
        raise HTTPException(
            status_code=400, detail=f"وضعیت نامعتبر است: {payload.status}"
        )

    res = await db.execute(
        select(Order)
        .options(
            selectinload(Order.items),
            selectinload(Order.user),
            selectinload(Order.bank_card),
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

    # Price / Total Amount update (especially for catalog inquiry quotes)
    if payload.total_amount_irr is not None and payload.total_amount_irr > 0:
        order.total_amount_irr = payload.total_amount_irr
        order.items_total_irr = payload.total_amount_irr
        if order.items:
            order.items[0].unit_price_irr = payload.total_amount_irr // max(
                1, order.items[0].quantity
            )
            order.items[0].total_price_irr = payload.total_amount_irr

    # Status specific actions
    if new_status == OrderStatus.APPROVED.value:
        if not order.approved_at:
            order.approved_at = datetime.now(timezone.utc).replace(tzinfo=None)
        order.approved_by = f"وب‌پنل ({admin})"

        # Deduct inventory if not previously approved
        if old_status in [
            OrderStatus.PENDING_PAYMENT.value,
            OrderStatus.PENDING_APPROVAL.value,
        ]:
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
            order.shipped_at = datetime.now(timezone.utc).replace(tzinfo=None)
        order.shipped_by = f"وب‌پنل ({admin})"

    elif new_status in [OrderStatus.REJECTED.value, OrderStatus.CANCELLED.value]:
        if payload.admin_note:
            order.reject_reason = payload.admin_note
        await refund_order_wallet_if_needed(db, order, reason=payload.admin_note or "")
        await restore_order_inventory(db, order.id)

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
            reason=payload.admin_note,
        )
    except Exception:
        pass

    # Notify Customer in Telegram
    if payload.notify_customer:
        try:
            await send_order_followup_to_customer(
                bot=bot,
                session=db,
                order_id=order.id,
                new_status=new_status,
                extra_data={"reason": payload.admin_note},
            )
        except Exception:
            pass

    return JSONResponse(
        {
            "success": True,
            "message": f"وضعیت سفارش {order.order_number} با موفقیت به روزرسانی شد.",
            "status": order.status,
            "tracking_code": order.tracking_code,
        }
    )


@router.post("/api/orders/{order_id}/approve")
async def api_approve_order(
    order_id: int,
    admin: AdminUser = Depends(require_permission("receipts")),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(Order)
        .options(
            selectinload(Order.user),
            selectinload(Order.bank_card),
            selectinload(Order.items),
        )
        .where(Order.id == order_id)
    )
    order = res.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="سفارش یافت نشد")

    admin_display = admin.full_name or admin.username
    order.status = OrderStatus.APPROVED.value
    order.approved_by = f"وب‌پنل ({admin_display})"
    order.approved_at = datetime.now(timezone.utc).replace(tzinfo=None)
    await db.commit()

    # Award loyalty points
    await award_loyalty_points(db, order.id)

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
            admin_name=f"وب‌پنل ({admin_display})",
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
    try:
        await send_order_followup_to_customer(
            bot, db, order.id, OrderStatus.APPROVED.value
        )
    except Exception:
        pass

    return JSONResponse({"success": True})


@router.post("/api/orders/{order_id}/reject")
async def api_reject_order(
    order_id: int,
    payload: dict = Body(...),
    admin: AdminUser = Depends(require_permission("receipts")),
    db: AsyncSession = Depends(get_db),
):
    reason = payload.get("reason", "فیش نامعتبر")
    res = await db.execute(
        select(Order)
        .options(
            selectinload(Order.user),
            selectinload(Order.bank_card),
            selectinload(Order.items),
        )
        .where(Order.id == order_id)
    )
    order = res.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="سفارش یافت نشد")

    admin_display = admin.full_name or admin.username
    order.status = OrderStatus.REJECTED.value
    order.approved_by = f"وب‌پنل ({admin_display})"
    order.reject_reason = reason
    await refund_order_wallet_if_needed(db, order, reason=reason)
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
            reason=reason,
        )
    except Exception:
        pass

    # Notify Customer
    try:
        await send_order_followup_to_customer(
            bot, db, order.id, OrderStatus.REJECTED.value, {"reason": reason}
        )
    except Exception:
        pass

    return JSONResponse({"success": True})


@router.post("/orders/{order_id}/ship")
async def mark_order_shipped(
    order_id: int,
    admin: AdminUser = Depends(require_permission("orders_edit_shipping")),
    db: AsyncSession = Depends(get_db),
):
    res = await db.execute(
        select(Order)
        .options(selectinload(Order.user), selectinload(Order.items))
        .where(Order.id == order_id)
    )
    order = res.scalar_one_or_none()
    if order:
        admin_display = admin.full_name or admin.username
        order.status = OrderStatus.SHIPPED.value
        order.shipped_by = f"وب‌پنل ({admin_display})"
        if not order.shipped_at:
            order.shipped_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await db.commit()

        # Sync order status to WooCommerce
        try:
            from app.services.woocommerce import update_wc_order_status

            await update_wc_order_status(db, order.id, "SHIPPED")
        except Exception:
            pass

        # Notify customer
        try:
            await send_order_followup_to_customer(
                bot, db, order.id, OrderStatus.SHIPPED.value
            )
        except Exception:
            pass

    return RedirectResponse("/admin/orders", status_code=status.HTTP_302_FOUND)


@router.post("/api/orders/{order_id}/dispatch-tracking")
async def api_dispatch_tracking(
    order_id: int,
    payload: DispatchTrackingRequest,
    admin: AdminUser = Depends(require_permission("orders_edit_shipping")),
    db: AsyncSession = Depends(get_db),
):
    """
    Update tracking/courier/in-person pickup details, optionally transition status
    to SHIPPED/PROCESSING, and dispatch rich Telegram follow-up notification to customer.
    Allowed for: DEVELOPER, STORE_MANAGER, FULFILLMENT.
    """
    res = await db.execute(
        select(Order)
        .options(selectinload(Order.user), selectinload(Order.items))
        .where(Order.id == order_id)
    )
    order = res.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="سفارش یافت نشد")

    admin_display = admin.full_name or admin.username

    # Update delivery info
    order.delivery_type = (payload.delivery_type or "POST").upper()
    if payload.tracking_code is not None:
        order.tracking_code = payload.tracking_code.strip() or None
    if payload.courier_phone is not None:
        order.courier_phone = payload.courier_phone.strip() or None
    if payload.courier_name is not None:
        order.courier_name = payload.courier_name.strip() or None
    if payload.pickup_address is not None:
        order.pickup_address = payload.pickup_address.strip() or None
    if payload.pickup_hours is not None:
        order.pickup_hours = payload.pickup_hours.strip() or None
    if payload.shipping_note is not None:
        order.shipping_note = payload.shipping_note.strip() or None

    # Handle status transition
    status_changed = False
    target_status = (payload.new_status or "NO_CHANGE").upper()
    if target_status != "NO_CHANGE" and target_status in OrderStatus.__members__:
        order.status = target_status
        status_changed = True
        if target_status == OrderStatus.SHIPPED.value:
            order.shipped_by = f"وب‌پنل ({admin_display})"
            if not order.shipped_at:
                order.shipped_at = datetime.now(timezone.utc).replace(tzinfo=None)

    await db.commit()

    # Sync to WooCommerce if status changed
    if status_changed:
        try:
            from app.services.woocommerce import update_wc_order_status

            await update_wc_order_status(db, order.id, order.status)
        except Exception:
            pass

        # Update Supergroup topic
        try:
            await update_receipt_status_in_group(
                bot=bot,
                session=db,
                order=order,
                new_status=OrderStatus(order.status),
                admin_name=f"وب‌پنل ({admin_display})",
            )
        except Exception:
            pass

    # Notify customer in Telegram
    sent_notification = False
    if payload.notify_customer:
        sent_notification = await send_order_followup_to_customer(
            bot=bot, session=db, order_id=order.id, new_status=order.status
        )

    return JSONResponse(
        {
            "success": True,
            "message": f"اطلاعات تحویل برای سفارش {order.order_number} ثبت گردید.",
            "order_number": order.order_number,
            "status": order.status,
            "delivery_type": order.delivery_type,
            "tracking_code": order.tracking_code,
            "courier_phone": order.courier_phone,
            "notification_sent": sent_notification,
        }
    )
