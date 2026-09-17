from datetime import datetime, timedelta, timezone
from collections import defaultdict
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
from app.models.user import User
from app.services.currency import get_extended_pricing_config

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()


@router.get("/dashboard", response_class=HTMLResponse)
async def dashboard_view(
    request: Request,
    admin: AdminUser = Depends(require_permission("dashboard")),
    db: AsyncSession = Depends(get_db),
):
    # Rates and Extended Currency Settings
    pricing_conf = await get_extended_pricing_config(db)
    base_currency = pricing_conf.get("base_currency", "USD")
    currency_symbol = "AED" if base_currency == "AED" else "$"
    currency_label_fa = "درهم امارات" if base_currency == "AED" else "دلار آمریکا"
    usd_rate = pricing_conf["usd_rate"]
    aed_rate = pricing_conf["aed_rate"]
    margin_percent = pricing_conf["margin_percent"]
    fixed_fee = pricing_conf["fixed_fee"]

    # Today UTC start
    today_start = (
        datetime.now(timezone.utc)
        .replace(tzinfo=None)
        .replace(hour=0, minute=0, second=0, microsecond=0)
    )

    # Sales metrics
    tot_rev_res = await db.execute(
        select(func.sum(Order.total_amount_irr)).where(
            Order.status.in_([OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value])
        )
    )
    total_revenue = tot_rev_res.scalar() or 0

    today_orders_res = await db.execute(
        select(Order).where(Order.created_at >= today_start)
    )
    today_orders = today_orders_res.scalars().all()
    today_revenue = sum(
        o.total_amount_irr
        for o in today_orders
        if o.status in [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]
    )

    # Pending count
    pending_res = await db.execute(
        select(func.count(Order.id)).where(
            Order.status == OrderStatus.PENDING_APPROVAL.value
        )
    )
    pending_count = pending_res.scalar() or 0

    # Low stock count
    low_stock_res = await db.execute(
        select(func.count(Product.id)).where(
            Product.stock_quantity <= Product.low_stock_threshold,
            Product.is_active.is_(True),
        )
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
            "aed_rate": aed_rate,
            "pricing_base_currency": base_currency,
            "currency_symbol": currency_symbol,
            "currency_label_fa": currency_label_fa,
            "pricing_conf": pricing_conf,
            "margin_percent": margin_percent,
            "fixed_fee": fixed_fee,
            "total_revenue": total_revenue,
            "today_revenue": today_revenue,
            "pending_receipts_count": pending_count,
            "pending_orders_count": pending_count,
            "low_stock_count": low_stock_count,
            "recent_orders": recent_orders,
            "categories": categories,
        },
    )


@router.get("/api/admin/reports/chart-data")
async def api_chart_data(
    admin: AdminUser = Depends(require_permission("dashboard")),
    db: AsyncSession = Depends(get_db),
):
    # Calculate last 30 days
    thirty_days_ago = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        days=30
    )

    # Fetch orders from last 30 days
    orders_res = await db.execute(
        select(Order).where(Order.created_at >= thirty_days_ago)
    )
    orders = orders_res.scalars().all()

    # Fetch users from last 30 days
    users_res = await db.execute(select(User).where(User.created_at >= thirty_days_ago))
    users = users_res.scalars().all()

    # Aggregate Data
    sales_by_day = defaultdict(int)
    orders_by_day = defaultdict(int)
    users_by_day = defaultdict(int)
    status_counts = defaultdict(int)

    # Initialize last 30 days with 0
    labels = []
    for i in range(29, -1, -1):
        day = (
            datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=i)
        ).strftime("%Y-%m-%d")
        labels.append(day)
        sales_by_day[day] = 0
        orders_by_day[day] = 0
        users_by_day[day] = 0

    for o in orders:
        day_str = o.created_at.strftime("%Y-%m-%d")
        if day_str in sales_by_day:
            orders_by_day[day_str] += 1
            if o.status in [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]:
                sales_by_day[day_str] += o.total_amount_irr
        status_counts[o.status] += 1

    for u in users:
        day_str = u.created_at.strftime("%Y-%m-%d")
        if day_str in users_by_day:
            users_by_day[day_str] += 1

    return {
        "labels": labels,
        "sales_data": [sales_by_day[d] for d in labels],
        "orders_data": [orders_by_day[d] for d in labels],
        "users_data": [users_by_day[d] for d in labels],
        "status_labels": list(status_counts.keys()),
        "status_data": list(status_counts.values()),
    }
