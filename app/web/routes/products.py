import os
import uuid
import aiofiles
from fastapi import APIRouter, Request, Depends, Form, UploadFile, File, HTTPException, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.future import select
from sqlalchemy import desc
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from pathlib import Path
from typing import Optional

from app.config import settings
from app.database import get_db
from app.models.product import Product, Category, ProductVariation
from app.web.auth import require_admin
from app.services.currency import get_pricing_config, compute_toman_price

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()

@router.get("/products", response_class=HTMLResponse)
async def products_list(
    request: Request,
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    prods_res = await db.execute(
        select(Product)
        .options(selectinload(Product.category), selectinload(Product.variations))
        .order_by(desc(Product.id))
    )
    products = prods_res.scalars().all()

    cat_res = await db.execute(select(Category).order_by(Category.name))
    categories = cat_res.scalars().all()

    return templates.TemplateResponse(
        request=request,
        name="products.html",
        context={
            "active_page": "products",
            "products": products,
            "categories": categories,
        }
    )

@router.post("/products/add")
async def add_product(
    title: str = Form(...),
    brand: Optional[str] = Form(None),
    tags: Optional[str] = Form(None),
    category_id: Optional[int] = Form(None),
    product_type: str = Form("simple"),
    base_price_usd: Optional[float] = Form(None),
    fixed_price_irr: Optional[int] = Form(None),
    stock_quantity: int = Form(10),
    low_stock_threshold: int = Form(3),
    description: Optional[str] = Form(None),
    image: Optional[UploadFile] = File(None),
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    image_url = None
    if image and image.filename:
        ext = os.path.splitext(image.filename)[1] or ".jpg"
        unique_name = f"prod_{uuid.uuid4().hex[:8]}{ext}"
        save_path = settings.UPLOAD_DIR / "products" / unique_name
        async with aiofiles.open(save_path, "wb") as f:
            content = await image.read()
            await f.write(content)
        image_url = str(save_path)

    usd_rate, margin_percent, fixed_fee = await get_pricing_config(db)

    # Calculate initial current_price_irr
    if fixed_price_irr and fixed_price_irr > 0:
        current_price = fixed_price_irr
    elif base_price_usd and base_price_usd > 0:
        current_price = compute_toman_price(
            usd_price=base_price_usd,
            dollar_rate=usd_rate,
            margin_percent=margin_percent,
            fixed_fee=fixed_fee
        )
    else:
        current_price = 0

    new_prod = Product(
        title=title,
        brand=brand.strip() if brand and brand.strip() else None,
        tags=tags.strip() if tags and tags.strip() else None,
        category_id=category_id if category_id and category_id > 0 else None,
        product_type=product_type,
        base_price_usd=base_price_usd if base_price_usd and base_price_usd > 0 else None,
        fixed_price_irr=fixed_price_irr if fixed_price_irr and fixed_price_irr > 0 else None,
        current_price_irr=current_price,
        stock_quantity=max(0, stock_quantity),
        low_stock_threshold=max(1, low_stock_threshold),
        description=description,
        image_url=image_url,
        is_active=True
    )
    db.add(new_prod)
    await db.commit()

    # Bi-directional sync: push newly added product to WooCommerce
    try:
        from app.services.woocommerce import get_wc_config, push_product_to_wc
        wc_conf = await get_wc_config(db)
        if wc_conf.get("enabled"):
            await push_product_to_wc(db, new_prod)
    except Exception:
        pass

    return RedirectResponse("/admin/products", status_code=status.HTTP_302_FOUND)

@router.post("/products/{product_id}/variations/add")
async def add_product_variation(
    product_id: int,
    title: str = Form(...),
    base_price_usd: Optional[float] = Form(None),
    fixed_price_irr: Optional[int] = Form(None),
    stock_quantity: int = Form(10),
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    prod = await db.get(Product, product_id)
    if not prod:
        raise HTTPException(status_code=404, detail="محصول یافت نشد")

    prod.product_type = "variable"

    usd_rate, margin_percent, fixed_fee = await get_pricing_config(db)
    if fixed_price_irr and fixed_price_irr > 0:
        price = fixed_price_irr
    elif base_price_usd and base_price_usd > 0:
        price = compute_toman_price(base_price_usd, usd_rate, margin_percent, fixed_fee)
    else:
        price = prod.current_price_irr

    var = ProductVariation(
        product_id=prod.id,
        title=title.strip(),
        base_price_usd=base_price_usd,
        fixed_price_irr=fixed_price_irr,
        current_price_irr=price,
        stock_quantity=max(0, stock_quantity),
        is_active=True
    )
    db.add(var)
    await db.commit()

    # Bi-directional sync to WooCommerce
    try:
        from app.services.woocommerce import get_wc_config, push_product_to_wc
        wc_conf = await get_wc_config(db)
        if wc_conf.get("enabled"):
            await push_product_to_wc(db, prod)
    except Exception:
        pass

    return RedirectResponse("/admin/products", status_code=status.HTTP_302_FOUND)

@router.post("/variations/{variation_id}/delete")
async def delete_variation(
    variation_id: int,
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    var = await db.get(ProductVariation, variation_id)
    if var:
        prod = await db.get(Product, var.product_id)
        await db.delete(var)
        await db.commit()

        # Bi-directional sync to WooCommerce
        if prod:
            try:
                from app.services.woocommerce import get_wc_config, push_product_to_wc
                wc_conf = await get_wc_config(db)
                if wc_conf.get("enabled"):
                    await push_product_to_wc(db, prod)
            except Exception:
                pass

    return RedirectResponse("/admin/products", status_code=status.HTTP_302_FOUND)

@router.post("/categories/add")
async def add_category(
    name: str = Form(...),
    description: Optional[str] = Form(None),
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    cat = Category(name=name.strip(), description=description)
    db.add(cat)
    await db.commit()
    return RedirectResponse("/admin/products", status_code=status.HTTP_302_FOUND)

@router.post("/products/{product_id}/toggle")
async def toggle_product(
    product_id: int,
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    prod = await db.get(Product, product_id)
    if prod:
        prod.is_active = not prod.is_active
        await db.commit()
        # Bi-directional sync status with WooCommerce
        try:
            from app.services.woocommerce import get_wc_config, push_product_to_wc
            wc_conf = await get_wc_config(db)
            if wc_conf.get("enabled"):
                await push_product_to_wc(db, prod)
        except Exception:
            pass

    return RedirectResponse("/admin/products", status_code=status.HTTP_302_FOUND)

@router.post("/products/{product_id}/delete")
async def delete_product(
    product_id: int,
    admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    prod = await db.get(Product, product_id)
    if prod:
        if prod.wc_product_id:
            try:
                from app.services.woocommerce import get_wc_config, delete_wc_product
                wc_conf = await get_wc_config(db)
                if wc_conf.get("enabled"):
                    await delete_wc_product(prod.wc_product_id, db)
            except Exception:
                pass

        await db.delete(prod)
        await db.commit()
    return RedirectResponse("/admin/products", status_code=status.HTTP_302_FOUND)
