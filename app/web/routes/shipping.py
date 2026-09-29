import logging
from typing import Optional
from pathlib import Path
from fastapi import APIRouter, Depends, Request, Form, HTTPException, status
from fastapi.responses import RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.database import get_db
from app.models.shipping import ShippingMethod
from app.web.auth import require_permission
from app.models.admin_user import AdminUser
from app.services.cache import cache_delete

logger = logging.getLogger("store_bot.web.shipping")
router = APIRouter()

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

@router.get("/shipping")
async def shipping_view(
    request: Request,
    admin: AdminUser = Depends(require_permission("shipping")),
    db: AsyncSession = Depends(get_db)
):
    res = await db.execute(select(ShippingMethod).order_by(ShippingMethod.sort_order, ShippingMethod.id))
    methods = res.scalars().all()

    return templates.TemplateResponse(
        request=request,
        name="shipping.html",
        context={
            "active_page": "shipping",
            "current_admin": admin,
            "shipping_methods": methods,
        }
    )

@router.post("/shipping/add")
async def add_shipping_method(
    title: str = Form(...),
    cost_irr: int = Form(0),
    description: Optional[str] = Form(None),
    sort_order: int = Form(0),
    is_active: bool = Form(True),
    admin: AdminUser = Depends(require_permission("shipping")),
    db: AsyncSession = Depends(get_db)
):
    new_method = ShippingMethod(
        title=title.strip(),
        cost_irr=max(0, cost_irr),
        description=description.strip() if description else None,
        sort_order=sort_order,
        is_active=is_active
    )
    db.add(new_method)
    await db.commit()
    await cache_delete("webapp_bootstrap_global")

    return RedirectResponse("/admin/shipping", status_code=status.HTTP_302_FOUND)

@router.post("/shipping/{method_id}/toggle")
async def toggle_shipping_method(
    method_id: int,
    admin: AdminUser = Depends(require_permission("shipping")),
    db: AsyncSession = Depends(get_db)
):
    method = await db.get(ShippingMethod, method_id)
    if not method:
        raise HTTPException(status_code=404, detail="Shipping method not found")

    method.is_active = not method.is_active
    await db.commit()
    await cache_delete("webapp_bootstrap_global")

    return RedirectResponse("/admin/shipping", status_code=status.HTTP_302_FOUND)

@router.post("/shipping/{method_id}/edit")
async def edit_shipping_method(
    method_id: int,
    title: str = Form(...),
    cost_irr: int = Form(0),
    description: Optional[str] = Form(None),
    sort_order: int = Form(0),
    admin: AdminUser = Depends(require_permission("shipping")),
    db: AsyncSession = Depends(get_db)
):
    method = await db.get(ShippingMethod, method_id)
    if not method:
        raise HTTPException(status_code=404, detail="Shipping method not found")

    method.title = title.strip()
    method.cost_irr = max(0, cost_irr)
    method.description = description.strip() if description else None
    method.sort_order = sort_order
    await db.commit()
    await cache_delete("webapp_bootstrap_global")

    return RedirectResponse("/admin/shipping", status_code=status.HTTP_302_FOUND)

@router.post("/shipping/{method_id}/delete")
async def delete_shipping_method(
    method_id: int,
    admin: AdminUser = Depends(require_permission("shipping")),
    db: AsyncSession = Depends(get_db)
):
    method = await db.get(ShippingMethod, method_id)
    if not method:
        raise HTTPException(status_code=404, detail="Shipping method not found")

    await db.delete(method)
    await db.commit()
    await cache_delete("webapp_bootstrap_global")

    return RedirectResponse("/admin/shipping", status_code=status.HTTP_302_FOUND)
