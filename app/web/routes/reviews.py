from fastapi import APIRouter, Depends, Request, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from pathlib import Path

from app.database import get_db
from app.models.review import Review
from app.models.product import Product
from app.models.user import User
from app.models.admin_user import AdminUser
from app.web.auth import require_permission

router = APIRouter()
BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

@router.get("/reviews", response_class=HTMLResponse)
async def admin_reviews_list(
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(require_permission("reviews"))
):
    status_filter = request.query_params.get("status", "all")
    
    query = select(Review).options(selectinload(Review.user), selectinload(Review.product)).order_by(Review.created_at.desc())
    
    if status_filter == "pending":
        query = query.where(Review.is_approved == False)
    elif status_filter == "approved":
        query = query.where(Review.is_approved == True)
        
    res = await db.execute(query)
    reviews = res.scalars().all()
    
    return templates.TemplateResponse(
        request=request,
        name="reviews.html",
        context={
            "request": request,
            "current_admin": admin,
            "active_page": "reviews",
            "reviews": reviews,
            "status": status_filter
        }
    )

@router.post("/reviews/{review_id}/approve")
async def approve_review(
    review_id: int,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(require_permission("reviews"))
):
    review = await db.get(Review, review_id)
    if review:
        review.is_approved = True
        await db.commit()
    return RedirectResponse(url="/admin/reviews?status=pending", status_code=303)

@router.post("/reviews/{review_id}/delete")
async def delete_review(
    review_id: int,
    db: AsyncSession = Depends(get_db),
    admin: AdminUser = Depends(require_permission("reviews"))
):
    review = await db.get(Review, review_id)
    if review:
        await db.delete(review)
        await db.commit()
    return RedirectResponse(url="/admin/reviews", status_code=303)
