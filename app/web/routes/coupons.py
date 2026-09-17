import logging
from datetime import datetime
from fastapi import APIRouter, Request, Depends, Form, HTTPException, status
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.future import select
from sqlalchemy import desc
from sqlalchemy.ext.asyncio import AsyncSession
from pathlib import Path
from typing import Optional
from pydantic import BaseModel

from app.database import get_db
from app.models.coupon import Coupon, DiscountType
from app.web.auth import require_permission
from app.models.admin_user import AdminUser

logger = logging.getLogger("store_bot.coupons")
router = APIRouter()

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


class CouponValidateRequest(BaseModel):
    code: str
    order_amount_irr: int


@router.get("/coupons", response_class=HTMLResponse)
async def coupons_list(
    request: Request,
    admin: AdminUser = Depends(require_permission("coupons")),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Coupon).order_by(desc(Coupon.id)))
    coupons = result.scalars().all()

    return templates.TemplateResponse(
        request=request,
        name="coupons.html",
        context={
            "active_page": "coupons",
            "current_admin": admin,
            "coupons": coupons,
        },
    )


@router.post("/coupons/add")
async def add_coupon(
    code: str = Form(...),
    discount_type: str = Form(DiscountType.PERCENTAGE.value),
    discount_value: float = Form(...),
    max_discount_amount_irr: Optional[int] = Form(None),
    min_order_amount_irr: Optional[int] = Form(None),
    max_uses: Optional[int] = Form(None),
    expires_at_str: Optional[str] = Form(None),
    admin: AdminUser = Depends(require_permission("coupons")),
    db: AsyncSession = Depends(get_db),
):
    clean_code = code.strip().upper()
    existing = await db.execute(select(Coupon).where(Coupon.code == clean_code))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="این کد تخفیف قبلاً ثبت شده است.")

    expires_at = None
    if expires_at_str and expires_at_str.strip():
        try:
            expires_at = datetime.fromisoformat(expires_at_str.strip())
        except ValueError:
            pass

    coupon = Coupon(
        code=clean_code,
        discount_type=discount_type,
        discount_value=discount_value,
        max_discount_amount_irr=max_discount_amount_irr
        if max_discount_amount_irr and max_discount_amount_irr > 0
        else None,
        min_order_amount_irr=min_order_amount_irr
        if min_order_amount_irr and min_order_amount_irr > 0
        else None,
        max_uses=max_uses if max_uses and max_uses > 0 else None,
        expires_at=expires_at,
        is_active=True,
    )
    db.add(coupon)
    await db.commit()
    logger.info(f"Created coupon '{clean_code}' ({discount_type}: {discount_value})")

    return RedirectResponse("/admin/coupons", status_code=status.HTTP_302_FOUND)


@router.post("/coupons/{coupon_id}/toggle")
async def toggle_coupon(
    coupon_id: int,
    admin: AdminUser = Depends(require_permission("coupons")),
    db: AsyncSession = Depends(get_db),
):
    coupon = await db.get(Coupon, coupon_id)
    if coupon:
        coupon.is_active = not coupon.is_active
        await db.commit()
    return RedirectResponse("/admin/coupons", status_code=status.HTTP_302_FOUND)


@router.post("/coupons/{coupon_id}/delete")
async def delete_coupon(
    coupon_id: int,
    admin: AdminUser = Depends(require_permission("coupons")),
    db: AsyncSession = Depends(get_db),
):
    coupon = await db.get(Coupon, coupon_id)
    if coupon:
        await db.delete(coupon)
        await db.commit()
    return RedirectResponse("/admin/coupons", status_code=status.HTTP_302_FOUND)


@router.post("/api/coupon/validate")
async def api_validate_coupon(
    payload: CouponValidateRequest, db: AsyncSession = Depends(get_db)
):
    """API for Bot and Mini App to validate a coupon code and calculate discount"""
    clean_code = payload.code.strip().upper()
    result = await db.execute(select(Coupon).where(Coupon.code == clean_code))
    coupon = result.scalar_one_or_none()

    if not coupon:
        return JSONResponse(
            {"valid": False, "message": "کد تخفیف وارد شده معتبر نیست."},
            status_code=400,
        )

    is_valid, err_msg = coupon.is_valid(payload.order_amount_irr)
    if not is_valid:
        return JSONResponse({"valid": False, "message": err_msg}, status_code=400)

    discount = coupon.calculate_discount(payload.order_amount_irr)
    return JSONResponse(
        {
            "valid": True,
            "coupon_id": coupon.id,
            "code": coupon.code,
            "discount_type": coupon.discount_type,
            "discount_value": coupon.discount_value,
            "discount_amount_irr": discount,
            "formatted_discount": f"{discount:,.0f} تومان",
            "message": f"کد تخفیف با موفقیت اعمال شد ({discount:,.0f} تومان کسر شد).",
        }
    )
