from datetime import datetime
from fastapi import APIRouter, Request, Depends
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.future import select
from sqlalchemy import func, desc
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from pathlib import Path

from app.database import get_db
from app.models.order import Order, OrderStatus
from app.models.product import Product, Category
from app.web.auth import require_permission
from app.models.admin_user import AdminUser
from app.services.currency import get_pricing_config

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()

@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard_view(
    request: Request,
    admin: AdminUser = Depends(require_permission("dashboard")),
    db: AsyncSession = Depends(get_db)
):
    # Rates
    usd_rate, margin_percent, fixed_fee = await get_pricing_config(db)

    # Today UTC start
    today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)

    # Sales metrics
    tot_rev_res = await db.execute(
        select(func.sum(Order.total_amount_irr)).where(Order.status.in_([OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]))
    )
    total_revenue = tot_rev_res.scalar() or 0

    today_orders_res = await db.execute(
        select(Order).where(Order.created_at >= today_start)
    )
    today_orders = today_orders_res.scalars().all()
    today_revenue = sum(o.total_amount_irr for o in today_orders if o.status in [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value])

    # Pending count
    pending_res = await db.execute(
        select(func.count(Order.id)).where(Order.status == OrderStatus.PENDING_APPROVAL.value)
    )
    pending_count = pending_res.scalar() or 0

    # Low stock count
    low_stock_res = await db.execute(
        select(func.count(Product.id)).where(Product.stock_quantity <= Product.low_stock_threshold, Product.is_active.is_(True))
    )
    low_stock_count = low_stock_res.scalar() or 0

    # Recent orders
    recent_res = await db.execute(
        select(Order)
        .options(selectinload(Order.bank_card))
        .order_by(desc(Order.created_at))
        .limit(8)
    )
    recent_orders = recent_res.scalars().all()

    # Categories for quick add
    cat_res = await db.execute(select(Category).where(Category.is_active.is_(True)))
    categories = cat_res.scalars().all()

    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "active_page": "dashboard",
            "current_admin": admin,
            "usd_rate": usd_rate,
            "margin_percent": margin_percent,
            "fixed_fee": fixed_fee,
            "total_revenue": total_revenue,
            "today_revenue": today_revenue,
            "pending_receipts_count": pending_count,
            "pending_orders_count": pending_count,
            "low_stock_count": low_stock_count,
            "recent_orders": recent_orders,
            "categories": categories,
        }
    )
