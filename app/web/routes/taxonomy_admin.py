import logging
from typing import Optional
from pathlib import Path
from fastapi import APIRouter, Depends, Form, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.future import select
from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.admin_user import AdminUser
from app.models.product import Category, Product, Brand
from app.web.auth import require_permission
from app.services.seo import persian_slugify

logger = logging.getLogger("store_bot.taxonomy_admin")
router = APIRouter(tags=["admin_taxonomy"])

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def sanitize_input(val: Optional[str], max_length: int = 255) -> str:
    if not val:
        return ""
    import html

    cleaned = html.escape(val.strip())
    return cleaned[:max_length]


@router.get("/taxonomy", response_class=HTMLResponse)
async def taxonomy_manager_view(
    request: Request,
    active_tab: str = "categories",
    msg: Optional[str] = None,
    error: Optional[str] = None,
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    """View and manage categories and brands"""
    # 1. Fetch categories with product count
    cat_query = await db.execute(
        select(Category, func.count(Product.id).label("prod_count"))
        .outerjoin(Product, Product.category_id == Category.id)
        .group_by(Category.id)
        .order_by(Category.name)
    )
    categories_data = []
    for row in cat_query.all():
        cat, count = row[0], row[1]
        categories_data.append(
            {
                "id": cat.id,
                "name": cat.name,
                "description": cat.description or "",
                "is_active": cat.is_active,
                "created_at": cat.created_at,
                "prod_count": count,
            }
        )

    # 2. Fetch brands with product count
    brand_query = await db.execute(
        select(Brand, func.count(Product.id).label("prod_count"))
        .outerjoin(Product, func.lower(Product.brand) == func.lower(Brand.name))
        .group_by(Brand.id)
        .order_by(Brand.name)
    )
    brands_data = []
    for row in brand_query.all():
        b, count = row[0], row[1]
        brands_data.append(
            {
                "id": b.id,
                "name": b.name,
                "slug": b.slug,
                "logo_url": b.logo_url or "",
                "description": b.description or "",
                "is_active": b.is_active,
                "is_featured": b.is_featured,
                "prod_count": count,
            }
        )

    # Uncategorized count
    uncat_res = await db.execute(
        select(func.count(Product.id)).where(Product.category_id.is_(None))
    )
    uncategorized_count = uncat_res.scalar() or 0

    return templates.TemplateResponse(
        request=request,
        name="taxonomy_manager.html",
        context={
            "request": request,
            "current_admin": admin,
            "active_page": "taxonomy",
            "active_tab": active_tab,
            "categories": categories_data,
            "brands": brands_data,
            "uncategorized_count": uncategorized_count,
            "msg": msg,
            "error": error,
        },
    )


# ==========================================
# Category Endpoints
# ==========================================


@router.post("/categories/create")
async def create_category(
    name: str = Form(...),
    description: Optional[str] = Form(None),
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    clean_name = sanitize_input(name, 120)
    clean_desc = sanitize_input(description, 255)
    if not clean_name:
        return RedirectResponse(
            "/admin/taxonomy?active_tab=categories&error=نام+دسته‌بندی+الزامی+است",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    existing = await db.execute(
        select(Category).where(func.lower(Category.name) == clean_name.lower())
    )
    if existing.scalars().first():
        return RedirectResponse(
            "/admin/taxonomy?active_tab=categories&error=دسته‌بندی+با+این+نام+قبلا+ثبت+شده+است",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    cat = Category(name=clean_name, description=clean_desc, is_active=True)
    db.add(cat)
    await db.commit()
    return RedirectResponse(
        "/admin/taxonomy?active_tab=categories&msg=دسته‌بندی+جدید+با+موفقیت+ایجاد+شد",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/categories/{category_id}/edit")
async def edit_category(
    category_id: int,
    name: str = Form(...),
    description: Optional[str] = Form(None),
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    clean_name = sanitize_input(name, 120)
    clean_desc = sanitize_input(description, 255)
    if not clean_name:
        return RedirectResponse(
            "/admin/taxonomy?active_tab=categories&error=نام+دسته‌بندی+نمی‌تواند+خالی+باشد",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    cat = await db.get(Category, category_id)
    if not cat:
        return RedirectResponse(
            "/admin/taxonomy?active_tab=categories&error=دسته‌بندی+یافت+نشد",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    # Check unique
    existing = await db.execute(
        select(Category).where(
            func.lower(Category.name) == clean_name.lower(), Category.id != category_id
        )
    )
    if existing.scalars().first():
        return RedirectResponse(
            "/admin/taxonomy?active_tab=categories&error=نام+دسته‌بندی+تکراری+است",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    cat.name = clean_name
    cat.description = clean_desc
    await db.commit()
    return RedirectResponse(
        "/admin/taxonomy?active_tab=categories&msg=تغییرات+دسته‌بندی+با+موفقیت+ذخیره+شد",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/categories/{category_id}/toggle")
async def toggle_category(
    category_id: int,
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    cat = await db.get(Category, category_id)
    if cat:
        cat.is_active = not cat.is_active
        await db.commit()
    return RedirectResponse(
        "/admin/taxonomy?active_tab=categories&msg=وضعیت+دسته‌بندی+به‌روزرسانی+شد",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/categories/{category_id}/delete")
async def delete_category(
    category_id: int,
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    cat = await db.get(Category, category_id)
    if cat:
        # Reassign products to None
        await db.execute(
            update(Product)
            .where(Product.category_id == category_id)
            .values(category_id=None)
        )
        await db.delete(cat)
        await db.commit()
        return RedirectResponse(
            "/admin/taxonomy?active_tab=categories&msg=دسته‌بندی+حذف+شد+و+کالاهای+آن+به+بدون+دسته‌بندی+منتقل+شدند",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        "/admin/taxonomy?active_tab=categories&error=دسته‌بندی+یافت+نشد",
        status_code=status.HTTP_303_SEE_OTHER,
    )


# ==========================================
# Brand Endpoints
# ==========================================


@router.post("/brands/create")
async def create_brand(
    name: str = Form(...),
    description: Optional[str] = Form(None),
    logo_url: Optional[str] = Form(None),
    is_featured: Optional[str] = Form(None),
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    clean_name = sanitize_input(name, 120)
    clean_desc = sanitize_input(description, 255)
    clean_logo = sanitize_input(logo_url, 500)
    featured = bool(is_featured and is_featured.lower() in ("true", "1", "on", "yes"))

    if not clean_name:
        return RedirectResponse(
            "/admin/taxonomy?active_tab=brands&error=نام+برند+الزامی+است",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    existing = await db.execute(
        select(Brand).where(func.lower(Brand.name) == clean_name.lower())
    )
    if existing.scalars().first():
        return RedirectResponse(
            "/admin/taxonomy?active_tab=brands&error=برند+با+این+نام+قبلا+ثبت+شده+است",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    slug = persian_slugify(clean_name)
    b = Brand(
        name=clean_name,
        slug=slug,
        description=clean_desc,
        logo_url=clean_logo,
        is_featured=featured,
        is_active=True,
    )
    db.add(b)
    await db.commit()
    return RedirectResponse(
        "/admin/taxonomy?active_tab=brands&msg=برند+جدید+با+موفقیت+ایجاد+شد",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/brands/{brand_id}/edit")
async def edit_brand(
    brand_id: int,
    name: str = Form(...),
    description: Optional[str] = Form(None),
    logo_url: Optional[str] = Form(None),
    is_featured: Optional[str] = Form(None),
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    clean_name = sanitize_input(name, 120)
    clean_desc = sanitize_input(description, 255)
    clean_logo = sanitize_input(logo_url, 500)
    featured = bool(is_featured and is_featured.lower() in ("true", "1", "on", "yes"))

    if not clean_name:
        return RedirectResponse(
            "/admin/taxonomy?active_tab=brands&error=نام+برند+نمی‌تواند+خالی+باشد",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    b = await db.get(Brand, brand_id)
    if not b:
        return RedirectResponse(
            "/admin/taxonomy?active_tab=brands&error=برند+یافت+نشد",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    old_name = b.name
    # Check unique
    existing = await db.execute(
        select(Brand).where(
            func.lower(Brand.name) == clean_name.lower(), Brand.id != brand_id
        )
    )
    if existing.scalars().first():
        return RedirectResponse(
            "/admin/taxonomy?active_tab=brands&error=نام+برند+تکراری+است",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    b.name = clean_name
    b.slug = persian_slugify(clean_name)
    b.description = clean_desc
    b.logo_url = clean_logo
    b.is_featured = featured

    # If brand name changed, cascade update to all Products
    if old_name != clean_name:
        await db.execute(
            update(Product).where(Product.brand == old_name).values(brand=clean_name)
        )

    await db.commit()
    return RedirectResponse(
        "/admin/taxonomy?active_tab=brands&msg=تغییرات+برند+با+موفقیت+ثبت+و+در+محصولات+اعمال+شد",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/brands/{brand_id}/toggle")
async def toggle_brand(
    brand_id: int,
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    b = await db.get(Brand, brand_id)
    if b:
        b.is_active = not b.is_active
        await db.commit()
    return RedirectResponse(
        "/admin/taxonomy?active_tab=brands&msg=وضعیت+برند+به‌روزرسانی+شد",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/brands/{brand_id}/delete")
async def delete_brand(
    brand_id: int,
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    b = await db.get(Brand, brand_id)
    if b:
        # Clear brand on products
        await db.execute(
            update(Product).where(Product.brand == b.name).values(brand=None)
        )
        await db.delete(b)
        await db.commit()
        return RedirectResponse(
            "/admin/taxonomy?active_tab=brands&msg=برند+حذف+شد+و+از+محصولات+مربوطه+برداشته+شد",
            status_code=status.HTTP_303_SEE_OTHER,
        )
    return RedirectResponse(
        "/admin/taxonomy?active_tab=brands&error=برند+یافت+نشد",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.post("/brands/sync")
async def sync_brands_from_products(
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    """Auto-discover and create Brand records from existing products that don't have a Brand record"""
    prod_res = await db.execute(
        select(Product.brand)
        .where(Product.brand.isnot(None), Product.brand != "")
        .distinct()
    )
    product_brands = [
        row[0].strip() for row in prod_res.all() if row[0] and row[0].strip()
    ]

    existing_res = await db.execute(select(Brand.name))
    existing_brands = {row[0].lower() for row in existing_res.all()}

    added_count = 0
    for b_name in product_brands:
        if b_name.lower() not in existing_brands:
            new_b = Brand(
                name=b_name,
                slug=persian_slugify(b_name),
                description=f"برند تخصصی {b_name}",
                is_active=True,
                is_featured=True,
            )
            db.add(new_b)
            existing_brands.add(b_name.lower())
            added_count += 1

    if added_count > 0:
        await db.commit()
        msg = f"{added_count}+برند+جدید+از+محصولات+موجود+شناسایی+و+ایجاد+شد."
    else:
        msg = "تمامی+برندهای+محصولات+قبلاً+در+سیستم+ثبت+شده‌اند."

    return RedirectResponse(
        f"/admin/taxonomy?active_tab=brands&msg={msg}",
        status_code=status.HTTP_303_SEE_OTHER,
    )
