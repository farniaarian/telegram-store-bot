import os
import io
import json
import uuid
import csv
import hashlib
import httpx
import aiofiles
import openpyxl
from fastapi import (
    APIRouter,
    Request,
    Depends,
    Form,
    UploadFile,
    File,
    HTTPException,
    status,
    Query,
    BackgroundTasks,
)
from fastapi.responses import HTMLResponse, RedirectResponse, Response, JSONResponse
import asyncio
from fastapi.templating import Jinja2Templates
from sqlalchemy.future import select
from sqlalchemy import desc, func, update, delete, or_, and_
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from pathlib import Path
from typing import Optional, List, Literal, Any, Tuple
from pydantic import BaseModel, Field

from app.config import settings
from app.database import get_db
from app.models.product import Product, Category, ProductVariation
from app.models.order import OrderItem
from app.models.wishlist import WishlistItem
from app.models.review import Review
from app.utils.security import sanitize_html_rich
from app.web.auth import require_admin, require_permission
from app.models.admin_user import AdminUser
from datetime import datetime, timezone


def parse_form_datetime(val: Optional[str]) -> Optional[datetime]:
    """Parse HTML datetime-local or ISO string to datetime object."""
    if not val or not str(val).strip():
        return None
    val_str = str(val).strip()
    try:
        return datetime.fromisoformat(val_str)
    except Exception:
        for fmt in (
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d",
        ):
            try:
                return datetime.strptime(val_str, fmt)
            except Exception:
                pass
    return None

from app.services.currency import (
    get_pricing_config,
    compute_toman_price,
    get_setting_value,
    get_extended_pricing_config,
)
import re
import logging
from app.services.excel_exporter import (
    export_products_to_excel,
    resolve_product_image_path,
)
from app.utils.security import is_valid_image
from app.services.cache import cache_delete

logger = logging.getLogger("store_bot.routes.products")

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

router = APIRouter()


@router.get("/products", response_class=HTMLResponse)
async def products_list(
    request: Request,
    category_id: Optional[str] = None,
    brand: Optional[str] = None,
    search: Optional[str] = None,
    stock_status: Optional[str] = None,
    product_type: Optional[str] = None,
    has_image: Optional[str] = None,
    sale_status: Optional[str] = None,
    admin: AdminUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not (admin.has_permission("products") or admin.has_permission("products_view")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="شما دسترسی لازم برای مشاهده محصولات و انبار را ندارید.",
        )

    clean_category_id: Optional[int] = None
    if category_id is not None:
        cat_str = str(category_id).strip()
        if cat_str.isdigit():
            clean_category_id = int(cat_str)

    query = (
        select(Product)
        .options(selectinload(Product.category), selectinload(Product.variations))
        .order_by(desc(Product.id))
    )

    if clean_category_id:
        query = query.where(Product.category_id == clean_category_id)

    if brand and brand.strip():
        query = query.where(Product.brand == brand.strip())

    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.where(
            (Product.title.ilike(term))
            | (Product.description.ilike(term))
            | (Product.tags.ilike(term))
            | (Product.brand.ilike(term))
        )

    if stock_status == "low":
        query = query.where(
            Product.stock_quantity <= Product.low_stock_threshold,
            Product.stock_quantity > 0,
        )
    elif stock_status == "out":
        query = query.where(Product.stock_quantity <= 0)
    elif stock_status == "in":
        query = query.where(Product.stock_quantity > 0)

    if product_type == "simple":
        query = query.where(Product.product_type != "variable")
    elif product_type == "variable":
        query = query.where(Product.product_type == "variable")

    if has_image == "yes":
        query = query.where(Product.image_url.isnot(None), Product.image_url != "")
    elif has_image == "no":
        query = query.where((Product.image_url.is_(None)) | (Product.image_url == ""))

    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    if sale_status == "on_sale":
        query = query.where(
            or_(
                and_(
                    Product.compare_at_price_irr.isnot(None),
                    Product.compare_at_price_irr > Product.current_price_irr,
                ),
                and_(
                    Product.special_sale_until.isnot(None),
                    Product.special_sale_until > now_utc,
                ),
            )
        )
    elif sale_status == "upcoming":
        query = query.where(
            Product.sale_starts_at.isnot(None),
            Product.sale_starts_at > now_utc,
        )

    prods_res = await db.execute(query)
    products = prods_res.scalars().all()

    img_counts_res = await db.execute(
        select(
            func.count().filter(Product.image_url.isnot(None), Product.image_url != ""),
            func.count().filter(
                (Product.image_url.is_(None)) | (Product.image_url == "")
            ),
        )
    )
    img_counts = img_counts_res.one_or_none()
    total_with_img = img_counts[0] if img_counts else 0
    total_without_img = img_counts[1] if img_counts else 0

    sale_counts_res = await db.execute(
        select(
            func.count().filter(
                or_(
                    and_(
                        Product.compare_at_price_irr.isnot(None),
                        Product.compare_at_price_irr > Product.current_price_irr,
                    ),
                    and_(
                        Product.special_sale_until.isnot(None),
                        Product.special_sale_until > now_utc,
                    ),
                )
            ),
            func.count().filter(
                Product.sale_starts_at.isnot(None),
                Product.sale_starts_at > now_utc,
            ),
        )
    )
    sale_counts = sale_counts_res.one_or_none()
    total_on_sale = sale_counts[0] if sale_counts else 0
    total_upcoming = sale_counts[1] if sale_counts else 0

    cat_res = await db.execute(select(Category).order_by(Category.name))
    categories = cat_res.scalars().all()

    brands_res = await db.execute(
        select(Product.brand)
        .where(Product.brand.isnot(None), Product.brand != "")
        .distinct()
        .order_by(Product.brand)
    )
    brands = [b for b in brands_res.scalars().all() if b and b.strip()]

    pricing_conf = await get_extended_pricing_config(db)
    base_currency = pricing_conf.get("base_currency", "USD")
    currency_label_fa = "درهم امارات" if base_currency == "AED" else "دلار آمریکا"
    currency_symbol = "AED" if base_currency == "AED" else "$"

    return templates.TemplateResponse(
        request=request,
        name="products.html",
        context={
            "active_page": "products",
            "current_admin": admin,
            "products": products,
            "categories": categories,
            "brands": brands,
            "selected_category": clean_category_id,
            "selected_brand": brand or "",
            "search_query": search or "",
            "selected_stock": stock_status or "",
            "selected_type": product_type or "",
            "selected_has_image": has_image or "",
            "selected_sale_status": sale_status or "",
            "total_with_img": total_with_img,
            "total_without_img": total_without_img,
            "total_on_sale": total_on_sale,
            "total_upcoming": total_upcoming,
            "pricing_base_currency": base_currency,
            "currency_label_fa": currency_label_fa,
            "currency_symbol": currency_symbol,
            "pricing_conf": pricing_conf,
        },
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
    compare_at_price_irr: Optional[int] = Form(None),
    special_sale_until: Optional[str] = Form(None),
    sale_starts_at: Optional[str] = Form(None),
    custom_margin_percent: Optional[float] = Form(None),
    custom_fixed_fee: Optional[int] = Form(None),
    wholesale_price_usd: Optional[float] = Form(None),
    wholesale_price_irr: Optional[int] = Form(None),
    visitor_price_usd: Optional[float] = Form(None),
    visitor_price_irr: Optional[int] = Form(None),
    min_wholesale_quantity: int = Form(1),
    stock_quantity: int = Form(10),
    low_stock_threshold: int = Form(3),
    description: Optional[str] = Form(None),
    is_catalog: Optional[str] = Form(None),
    variations_json: Optional[str] = Form(None),
    image: Optional[UploadFile] = File(None),
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    is_catalog_bool = bool(
        is_catalog and str(is_catalog).lower() in ["true", "1", "on"]
    )
    image_url = None
    if image and image.filename:
        content = await image.read()
        if not is_valid_image(content):
            raise HTTPException(
                status_code=400,
                detail="فرمت تصویر نامعتبر است. تنها تصاویر JPEG، PNG و WEBP مجاز هستند.",
            )
        ext = os.path.splitext(image.filename)[1].lower()
        if ext not in [".jpg", ".jpeg", ".png", ".webp"]:
            ext = ".jpg"
        unique_name = f"prod_{uuid.uuid4().hex[:8]}{ext}"
        save_path = settings.UPLOAD_DIR / "products" / unique_name
        async with aiofiles.open(save_path, "wb") as f:
            await f.write(content)
        image_url = str(save_path)

    usd_rate, global_margin, global_fee = await get_pricing_config(db)
    margin_mode = await get_setting_value(db, "margin_mode", "MARKUP")

    p_margin = (
        custom_margin_percent if custom_margin_percent is not None else global_margin
    )
    p_fee = float(custom_fixed_fee) if custom_fixed_fee is not None else global_fee

    # Calculate initial retail price
    if fixed_price_irr and fixed_price_irr > 0:
        current_price = fixed_price_irr
    elif base_price_usd and base_price_usd > 0:
        current_price = compute_toman_price(
            usd_price=base_price_usd,
            dollar_rate=usd_rate,
            margin_percent=p_margin,
            fixed_fee=p_fee,
            margin_mode=margin_mode,
        )
    else:
        current_price = 0

    # Calculate wholesale price
    final_wholesale_irr = wholesale_price_irr
    if not final_wholesale_irr and wholesale_price_usd and wholesale_price_usd > 0:
        final_wholesale_irr = compute_toman_price(
            usd_price=wholesale_price_usd,
            dollar_rate=usd_rate,
            margin_percent=min(p_margin, 5.0),
            fixed_fee=0,
            margin_mode=margin_mode,
        )

    # Calculate visitor price
    final_visitor_irr = visitor_price_irr
    if not final_visitor_irr and visitor_price_usd and visitor_price_usd > 0:
        final_visitor_irr = compute_toman_price(
            usd_price=visitor_price_usd,
            dollar_rate=usd_rate,
            margin_percent=min(p_margin, 5.0),
            fixed_fee=0,
            margin_mode=margin_mode,
        )

    new_prod = Product(
        title=title.strip(),
        brand=brand.strip() if brand and brand.strip() else None,
        tags=tags.strip() if tags and tags.strip() else None,
        category_id=category_id if category_id and category_id > 0 else None,
        product_type=product_type,
        base_price_usd=base_price_usd
        if base_price_usd and base_price_usd > 0
        else None,
        fixed_price_irr=fixed_price_irr
        if fixed_price_irr and fixed_price_irr > 0
        else None,
        current_price_irr=current_price,
        compare_at_price_irr=compare_at_price_irr
        if compare_at_price_irr and compare_at_price_irr > 0
        else None,
        special_sale_until=parse_form_datetime(special_sale_until),
        sale_starts_at=parse_form_datetime(sale_starts_at),
        custom_margin_percent=custom_margin_percent,
        custom_fixed_fee=custom_fixed_fee,
        wholesale_price_usd=wholesale_price_usd,
        wholesale_price_irr=final_wholesale_irr,
        visitor_price_usd=visitor_price_usd,
        visitor_price_irr=final_visitor_irr,
        min_wholesale_quantity=max(1, min_wholesale_quantity),
        stock_quantity=max(0, stock_quantity),
        low_stock_threshold=max(1, low_stock_threshold),
        description=sanitize_html_rich(description),
        image_url=image_url,
        is_active=True,
        is_catalog=is_catalog_bool,
    )
    db.add(new_prod)
    await db.flush()

    # Parse and add inline variations if provided
    if product_type == "variable" and variations_json and variations_json.strip():
        try:
            vars_list = json.loads(variations_json.strip())
            for v_item in vars_list:
                v_title = str(v_item.get("title", "")).strip()
                if not v_title:
                    continue
                v_usd = (
                    float(v_item["base_price_usd"])
                    if v_item.get("base_price_usd")
                    else None
                )
                v_fixed = (
                    int(v_item["fixed_price_irr"])
                    if v_item.get("fixed_price_irr")
                    else None
                )
                v_stock = int(v_item.get("stock_quantity", 10))
                v_ws_usd = (
                    float(v_item["wholesale_price_usd"])
                    if v_item.get("wholesale_price_usd")
                    else None
                )
                v_ws_irr = (
                    int(v_item["wholesale_price_irr"])
                    if v_item.get("wholesale_price_irr")
                    else None
                )
                v_vis_usd = (
                    float(v_item["visitor_price_usd"])
                    if v_item.get("visitor_price_usd")
                    else None
                )
                v_vis_irr = (
                    int(v_item["visitor_price_irr"])
                    if v_item.get("visitor_price_irr")
                    else None
                )
                v_mrg = (
                    float(v_item["custom_margin_percent"])
                    if v_item.get("custom_margin_percent")
                    else p_margin
                )
                v_fee = (
                    float(v_item["custom_fixed_fee"])
                    if v_item.get("custom_fixed_fee")
                    else p_fee
                )

                if v_fixed and v_fixed > 0:
                    v_calc_price = v_fixed
                elif v_usd and v_usd > 0:
                    v_calc_price = compute_toman_price(
                        v_usd, usd_rate, v_mrg, v_fee, margin_mode=margin_mode
                    )
                else:
                    v_calc_price = current_price

                if not v_ws_irr and v_ws_usd and v_ws_usd > 0:
                    v_ws_irr = compute_toman_price(
                        v_ws_usd, usd_rate, min(v_mrg, 5.0), 0, margin_mode=margin_mode
                    )

                if not v_vis_irr and v_vis_usd and v_vis_usd > 0:
                    v_vis_irr = compute_toman_price(
                        v_vis_usd, usd_rate, min(v_mrg, 5.0), 0, margin_mode=margin_mode
                    )

                var_obj = ProductVariation(
                    product_id=new_prod.id,
                    title=v_title,
                    base_price_usd=v_usd,
                    fixed_price_irr=v_fixed,
                    current_price_irr=v_calc_price,
                    custom_margin_percent=v_mrg,
                    custom_fixed_fee=int(v_fee) if v_fee else None,
                    wholesale_price_usd=v_ws_usd,
                    wholesale_price_irr=v_ws_irr,
                    visitor_price_usd=v_vis_usd,
                    visitor_price_irr=v_vis_irr,
                    min_wholesale_quantity=max(1, min_wholesale_quantity),
                    stock_quantity=max(0, v_stock),
                    is_active=True,
                )
                db.add(var_obj)
        except Exception:
            pass

    await db.commit()

    # Bi-directional sync: push newly added product to WooCommerce
    try:
        from app.services.woocommerce import get_wc_config, push_product_to_wc

        wc_conf = await get_wc_config(db)
        if wc_conf.get("enabled"):
            await push_product_to_wc(db, new_prod)
    except Exception:
        pass

    # Auto-post newly added product to Telegram Channel if enabled
    try:
        from app.services.channel import auto_post_product_if_enabled
        from app.bot.bot_instance import bot

        await auto_post_product_if_enabled(bot, db, new_prod.id)
    except Exception:
        pass

    await cache_delete("webapp_bootstrap_global")
    return RedirectResponse("/admin/products", status_code=status.HTTP_302_FOUND)


@router.post("/products/{product_id}/post-channel")
async def api_post_product_channel(
    product_id: int,
    admin: AdminUser = Depends(require_permission("channel")),
    db: AsyncSession = Depends(get_db),
):
    """Post product to Telegram channel from products table"""
    from app.services.channel import send_product_to_channel
    from app.bot.bot_instance import bot

    res = await send_product_to_channel(bot, db, product_id)
    return JSONResponse(res)


@router.post("/products/{product_id}/variations/add")
async def add_product_variation(
    product_id: int,
    title: str = Form(...),
    base_price_usd: Optional[float] = Form(None),
    fixed_price_irr: Optional[int] = Form(None),
    custom_margin_percent: Optional[float] = Form(None),
    custom_fixed_fee: Optional[int] = Form(None),
    wholesale_price_usd: Optional[float] = Form(None),
    wholesale_price_irr: Optional[int] = Form(None),
    visitor_price_usd: Optional[float] = Form(None),
    visitor_price_irr: Optional[int] = Form(None),
    min_wholesale_quantity: int = Form(1),
    stock_quantity: int = Form(10),
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    prod = await db.get(Product, product_id)
    if not prod:
        raise HTTPException(status_code=404, detail="محصول یافت نشد")

    prod.product_type = "variable"

    usd_rate, global_margin, global_fee = await get_pricing_config(db)
    margin_mode = await get_setting_value(db, "margin_mode", "MARKUP")

    p_margin = (
        custom_margin_percent
        if custom_margin_percent is not None
        else (prod.custom_margin_percent or global_margin)
    )
    p_fee = (
        float(custom_fixed_fee)
        if custom_fixed_fee is not None
        else (float(prod.custom_fixed_fee) if prod.custom_fixed_fee else global_fee)
    )

    if fixed_price_irr and fixed_price_irr > 0:
        price = fixed_price_irr
    elif base_price_usd and base_price_usd > 0:
        price = compute_toman_price(
            base_price_usd, usd_rate, p_margin, p_fee, margin_mode=margin_mode
        )
    else:
        price = prod.current_price_irr

    final_ws_irr = wholesale_price_irr
    if not final_ws_irr and wholesale_price_usd and wholesale_price_usd > 0:
        final_ws_irr = compute_toman_price(
            wholesale_price_usd,
            usd_rate,
            min(p_margin, 5.0),
            0,
            margin_mode=margin_mode,
        )

    final_vis_irr = visitor_price_irr
    if not final_vis_irr and visitor_price_usd and visitor_price_usd > 0:
        final_vis_irr = compute_toman_price(
            visitor_price_usd, usd_rate, min(p_margin, 5.0), 0, margin_mode=margin_mode
        )

    var = ProductVariation(
        product_id=prod.id,
        title=title.strip(),
        base_price_usd=base_price_usd,
        fixed_price_irr=fixed_price_irr,
        current_price_irr=price,
        custom_margin_percent=custom_margin_percent,
        custom_fixed_fee=custom_fixed_fee,
        wholesale_price_usd=wholesale_price_usd,
        wholesale_price_irr=final_ws_irr,
        visitor_price_usd=visitor_price_usd,
        visitor_price_irr=final_vis_irr,
        min_wholesale_quantity=max(1, min_wholesale_quantity),
        stock_quantity=max(0, stock_quantity),
        is_active=True,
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

    await cache_delete("webapp_bootstrap_global")
    return RedirectResponse("/admin/products", status_code=status.HTTP_302_FOUND)


@router.get("/products/export-template")
async def export_products_template(
    admin: AdminUser = Depends(require_permission("products")),
):
    """Generate and download a clean Excel template with Persian headers and sample rows"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Products Template"

    headers = [
        "نوع محصول (simple/variable/variation)",
        "شناسه والد (برای تنوع)",
        "عنوان کالا یا مدل",
        "برند",
        "دسته‌بندی",
        "برچسب‌ها (با کاما)",
        "قیمت دلاری ($)",
        "قیمت ثابت تومانی",
        "حاشیه سود اختصاصی (٪)",
        "کارمزد اختصاصی (تومان)",
        "قیمت عمده دلاری ($)",
        "قیمت عمده تومانی",
        "حداقل تعداد عمده",
        "موجودی انبار",
        "آستانه هشدار انبار",
        "توضیحات",
    ]
    ws.append(headers)

    # Sample rows
    ws.append(
        [
            "simple",
            "",
            "پاوربانک 20000 فست شارژ",
            "Xiaomi",
            "لوازم جانبی",
            "پرفروش,شارژ_سریع",
            18.5,
            "",
            15.0,
            20000,
            16.0,
            "",
            5,
            25,
            3,
            "پاوربانک با دو خروجی USB",
        ]
    )
    ws.append(
        [
            "variable",
            "",
            "غذای سگ رفلکس پلاس",
            "Reflex",
            "غذای سگ",
            "پریمیوم,سگ_بالغ",
            "",
            "",
            15.0,
            25000,
            "",
            "",
            1,
            0,
            3,
            "غذای خشک بالانس شده سگ",
        ]
    )
    ws.append(
        [
            "variation",
            "",
            "طعم بره و برنج - ۳ کیلوگرم",
            "",
            "",
            "",
            14.0,
            "",
            15.0,
            25000,
            12.5,
            "",
            5,
            12,
            2,
            "",
        ]
    )
    ws.append(
        [
            "variation",
            "",
            "طعم سالمون - ۱۵ کیلوگرم",
            "",
            "",
            "",
            72.0,
            "",
            15.0,
            25000,
            65.0,
            "",
            3,
            6,
            2,
            "",
        ]
    )

    stream = io.BytesIO()
    wb.save(stream)
    stream.seek(0)

    return Response(
        content=stream.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=products_template.xlsx"},
    )


@router.get("/products/export")
async def export_products_excel(
    category_id: Optional[str] = None,
    brand: Optional[str] = None,
    cols: Optional[str] = None,
    columns: Optional[List[str]] = Query(None),
    admin: AdminUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Generate and download product catalog in Excel format with customizable columns"""
    if not (admin.has_permission("products") or admin.has_permission("products_view")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="شما دسترسی لازم برای دریافت خروجی اکسل محصولات را ندارید.",
        )

    clean_category_id: Optional[int] = None
    if category_id is not None:
        cat_str = str(category_id).strip()
        if cat_str.isdigit():
            clean_category_id = int(cat_str)

    query = (
        select(Product)
        .options(selectinload(Product.category), selectinload(Product.variations))
        .order_by(desc(Product.id))
    )
    if clean_category_id:
        query = query.where(Product.category_id == clean_category_id)
    if brand and brand.strip():
        query = query.where(Product.brand == brand.strip())

    query = query.execution_options(yield_per=1000)
    result = await db.stream_scalars(query)

    products = []
    async for partition in result.partitions(100):
        products.extend(partition)

    selected_cols: Optional[List[str]] = None
    if columns:
        selected_cols = [c.strip() for c in columns if c.strip()]
    elif cols:
        selected_cols = [c.strip() for c in cols.split(",") if c.strip()]

    excel_bytes = export_products_to_excel(products, selected_columns=selected_cols)
    filename = f"products_catalog_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.post("/products/send-to-supergroup")
async def send_products_to_supergroup_route(
    request: Request,
    admin: AdminUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """
    Format selected product catalog columns into text messages and send them
    directly to the management supergroup (inventory topic).
    """
    if not (admin.has_permission("products") or admin.has_permission("products_view")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="شما دسترسی لازم برای دریافت یا ارسال خروجی کالاها را ندارید.",
        )

    category_id: Optional[str] = None
    brand: Optional[str] = None
    selected_cols: Optional[List[str]] = None

    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            body = await request.json()
            category_id = body.get("category_id")
            brand = body.get("brand")
            if body.get("columns"):
                selected_cols = [
                    str(c).strip() for c in body.get("columns") if str(c).strip()
                ]
            elif body.get("cols"):
                selected_cols = [
                    str(c).strip()
                    for c in str(body.get("cols")).split(",")
                    if str(c).strip()
                ]
        except Exception:
            pass
    else:
        form = await request.form()
        category_id = form.get("category_id")
        brand = form.get("brand")
        cols_list = form.getlist("columns")
        if cols_list:
            selected_cols = [str(c).strip() for c in cols_list if str(c).strip()]
        elif form.get("cols"):
            selected_cols = [
                str(c).strip()
                for c in str(form.get("cols")).split(",")
                if str(c).strip()
            ]

    clean_category_id: Optional[int] = None
    category_name: Optional[str] = None
    if category_id is not None:
        cat_str = str(category_id).strip()
        if cat_str.isdigit():
            clean_category_id = int(cat_str)
            cat_res = await db.execute(
                select(Category).where(Category.id == clean_category_id)
            )
            cat_obj = cat_res.scalar_one_or_none()
            if cat_obj:
                category_name = cat_obj.name

    query = (
        select(Product)
        .options(selectinload(Product.category), selectinload(Product.variations))
        .order_by(desc(Product.id))
    )
    if clean_category_id:
        query = query.where(Product.category_id == clean_category_id)
    if brand and str(brand).strip():
        query = query.where(Product.brand == str(brand).strip())

    query = query.execution_options(yield_per=1000)
    result = await db.stream_scalars(query)

    products = []
    async for partition in result.partitions(100):
        products.extend(partition)

    if not products:
        return JSONResponse(
            status_code=400,
            content={
                "success": False,
                "detail": "هیچ محصولی با فیلترهای انتخابی یافت نشد.",
            },
        )

    filter_desc_parts = []
    if category_name:
        filter_desc_parts.append(f"دسته‌بندی «{category_name}»")
    if brand and str(brand).strip():
        filter_desc_parts.append(f"برند «{str(brand).strip()}»")
    filter_desc = " و ".join(filter_desc_parts) if filter_desc_parts else "همه محصولات"

    from app.bot.bot_instance import bot
    from app.services.reporting import send_product_catalog_to_supergroup

    admin_name = admin.full_name or admin.username or "مدیریت"
    success, message, sent_count = await send_product_catalog_to_supergroup(
        bot=bot,
        session=db,
        products=products,
        selected_columns=selected_cols,
        filter_desc=filter_desc,
        admin_name=admin_name,
    )

    if not success:
        return JSONResponse(
            status_code=400,
            content={"success": False, "detail": message},
        )

    return {
        "success": True,
        "message": message,
        "sent_count": sent_count,
        "product_count": len(products),
    }

async def download_external_product_image(
    image_url: Optional[str], identifier: Any = ""
) -> Optional[str]:
    """
    Downloads product image from external website URL and stores it locally
    in settings.UPLOAD_DIR / "products".
    Returns local relative path '/uploads/products/{filename}'.
    If download fails or URL is invalid, falls back safely to original image_url.
    """
    if not image_url or not isinstance(image_url, str):
        return None
    image_url = image_url.strip()
    if not image_url or image_url in ("—", "-", "None", "null"):
        return None
    if not (image_url.startswith("http://") or image_url.startswith("https://")):
        return image_url

    try:
        clean_url = image_url.split("?")[0].split("#")[0]
        ext = os.path.splitext(clean_url)[1].lower()
        if not ext or ext not in [".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg"]:
            ext = ".jpg"

        url_hash = hashlib.md5(image_url.encode("utf-8")).hexdigest()[:10]
        safe_id = re.sub(r"[^\w\-]", "", str(identifier))[:16]
        prefix = f"ext_{safe_id}_" if safe_id else "ext_"
        filename = f"{prefix}{url_hash}{ext}"
        save_dir = settings.UPLOAD_DIR / "products"
        save_dir.mkdir(parents=True, exist_ok=True)
        local_file = save_dir / filename

        # Reuse if already downloaded
        if local_file.exists() and local_file.stat().st_size > 0:
            return f"/uploads/products/{filename}"

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(8.0, connect=4.0),
            follow_redirects=True,
            verify=False,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                )
            },
        ) as client:
            resp = await client.get(image_url)
            if resp.status_code == 200 and len(resp.content) > 0:
                async with aiofiles.open(local_file, "wb") as f:
                    await f.write(resp.content)
                logger.info(
                    f"Successfully downloaded external product image from {image_url} -> {filename}"
                )
                return f"/uploads/products/{filename}"
            else:
                logger.warning(
                    f"Failed downloading external image from {image_url}, status: {resp.status_code}"
                )
                return image_url
    except Exception as e:
        logger.warning(f"Error downloading external product image from {image_url}: {e}")
        return image_url


async def download_external_images_in_background(tasks: List[Tuple[int, str]]):
    """
    Downloads external product images in the background and updates product image_url.
    tasks: list of (product_id, external_image_url)
    """
    if not tasks:
        return
    sem = asyncio.Semaphore(5)

    async def _process_item(prod_id: int, url: str):
        async with sem:
            try:
                local_url = await download_external_product_image(url, identifier=str(prod_id))
                if local_url and local_url != url:
                    from app.database import AsyncSessionLocal
                    async with AsyncSessionLocal() as session:
                        p = await session.get(Product, prod_id)
                        if p:
                            p.image_url = local_url
                            await session.commit()
            except Exception as e:
                logger.warning(
                    f"Background image download failed for product {prod_id} ({url}): {e}"
                )

    try:
        await asyncio.gather(
            *[_process_item(pid, u) for pid, u in tasks], return_exceptions=True
        )
        await cache_delete("webapp_bootstrap_global")
    except Exception as e:
        logger.error(f"Error in background image downloading worker: {e}")


@router.post("/products/import-excel")
async def import_products_excel(
    file: UploadFile = File(...),
    background_tasks: BackgroundTasks = BackgroundTasks(),
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    """Import products and variations from Excel (.xlsx) or CSV file with full image support"""
    if not file.filename:
        raise HTTPException(status_code=400, detail="فایلی ارسال نشده است.")

    content = await file.read()
    filename_lower = file.filename.lower()

    rows = []
    embedded_images_by_row = {}

    if filename_lower.endswith(".csv"):
        text = None
        for enc in ("utf-8-sig", "utf-8", "cp1256", "latin1"):
            try:
                text = content.decode(enc)
                break
            except Exception:
                continue
        if text is None:
            text = content.decode("utf-8", errors="ignore")

        sample = text[:8192]
        delimiter = ","
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=";,|\t,")
            delimiter = dialect.delimiter
        except Exception:
            first_line = sample.split("\n")[0] if "\n" in sample else sample
            counts = {
                ";": first_line.count(";"),
                ",": first_line.count(","),
                "\t": first_line.count("\t"),
                "|": first_line.count("|"),
            }
            best_d = max(counts, key=counts.get)
            if counts[best_d] > 0:
                delimiter = best_d

        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        rows = list(reader)
    elif filename_lower.endswith(".xlsx") or filename_lower.endswith(".xls"):
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
        ws = wb.active
        for r in ws.iter_rows(values_only=True):
            rows.append(list(r))

        # Extract embedded images mapped by row index (1-indexed matching Excel)
        if hasattr(ws, "_images"):
            for im in ws._images:
                if hasattr(im, "anchor") and hasattr(im.anchor, "_from"):
                    r_idx = im.anchor._from.row + 1
                    embedded_images_by_row[r_idx] = im
    else:
        raise HTTPException(
            status_code=400, detail="فرمت فایل باید .xlsx یا .csv باشد."
        )

    if len(rows) < 2:
        raise HTTPException(status_code=400, detail="فایل فاقد ردیف اطلاعاتی است.")

    usd_rate, global_margin, global_fee = await get_pricing_config(db)
    margin_mode = await get_setting_value(db, "margin_mode", "MARKUP")

    created_count = 0
    updated_count = 0
    last_variable_product = None
    id_map: dict[Any, Any] = {}

    # Snapshot existing IDs and WC product IDs before loop starts to prevent newly created products
    # in this batch from colliding with or overwriting rows later in the same batch
    initial_existing_db_ids = set((await db.execute(select(Product.id))).scalars().all())
    initial_wc_map = dict(
        (
            await db.execute(
                select(Product.wc_product_id, Product.id).where(
                    Product.wc_product_id.isnot(None)
                )
            )
        ).all()
    )
    created_in_this_run = set()
    updated_in_this_run = set()
    external_image_tasks: List[Tuple[int, str]] = []

    FIELD_ALIASES = {
        "id": ["id", "کدمحصولid", "کدمحصول", "شناسه", "کدکالا", "productid"],
        "title": [
            "title",
            "عنوانکالا",
            "عنوان",
            "نامکالا",
            "ناممحصول",
            "عنوانکالایامدل",
            "name",
            "productname",
        ],
        "product_type": ["producttype", "type", "نوعمحصول", "نوع"],
        "parent_id": ["parentid", "شناسهوالد", "والد", "شناسهوالدتنوع"],
        "category": ["category", "دستهبندی", "دسته", "cat"],
        "brand": ["brand", "برند", "مارک"],
        "tags": ["tags", "برچسبها", "برچسب", "تگها", "تگ"],
        "base_price_usd": [
            "basepriceusd",
            "baseusd",
            "قیمتپایه",
            "قیمتپایهارزی",
            "قیمتدلاری",
        ],
        "fixed_price_irr": [
            "fixedpriceirr",
            "قیمتثابتتومان",
            "قیمتثابتتومانی",
            "قیمتثابت",
        ],
        "current_price_irr": [
            "currentpriceirr",
            "finalpriceirr",
            "قیمتنهاییتکفروشیتومان",
            "قیمتفروشتکتومان",
            "قیمتنهایی",
            "قیمتفروشتک",
            "قیمت",
        ],
        "custom_margin": [
            "custommarginpercent",
            "custommargin",
            "سوداختصاصی",
            "حاشیهسوداختصاصی",
            "حاشیهسود",
        ],
        "custom_fee": [
            "customfixedfee",
            "customfee",
            "کارمزدثابتتومان",
            "کارمزدتومان",
            "کارمزداختصاصیتومان",
            "کارمزدثابت",
        ],
        "wholesale_price_usd": [
            "wholesalepriceusd",
            "wsusd",
            "قیمتعمده",
            "قیمتعمدهارزی",
        ],
        "wholesale_price_irr": ["wholesalepriceirr", "wsirr", "قیمتعمدهتومان"],
        "min_wholesale_quantity": ["minwholesalequantity", "حداقلتعدادعمده"],
        "stock_quantity": ["stockquantity", "stock", "موجودیانبار", "موجودی"],
        "low_stock_threshold": ["lowstockthreshold", "آستانههشدارکسری", "آستانههشدار"],
        "is_active": ["isactive", "وضعیتفروشگاه", "وضعیتفعالغیرفعال", "وضعیت"],
        "wc_product_id": ["wcproductid", "شناسهووکامرس"],
        "description": ["description", "توضیحات", "توضیحاتکامل"],
        "image_url": [
            "آدرستصویر",
            "آدرسلینکتصویر",
            "لینکتصویر",
            "لینکوآدرستصویر",
            "imageurl",
            "image_url",
            "image",
            "تصویرمحصول",
            "عکس",
            "تصویر",
        ],
    }

    def _clean_str(val: Any) -> str:
        if val is None:
            return ""
        s = str(val).strip().lower()
        for ch in ["_", " ", "-", "(", ")", "$", "٪", "%", "،", ":", "↳"]:
            s = s.replace(ch, "")
        return s

    cleaned_headers = [_clean_str(h) for h in rows[0]]
    col_indexes = {}
    for field, aliases in FIELD_ALIASES.items():
        # First exact match
        for idx, ch in enumerate(cleaned_headers):
            if ch in aliases:
                col_indexes[field] = idx
                break
        # Fallback to substring match
        if field not in col_indexes:
            sorted_aliases = sorted(aliases, key=len, reverse=True)
            for idx, ch in enumerate(cleaned_headers):
                if any(alias in ch for alias in sorted_aliases):
                    col_indexes[field] = idx
                    break

    has_header_match = ("title" in col_indexes) or (
        "category" in col_indexes and "product_type" in col_indexes
    )
    if not has_header_match:
        # Fallback to positional 16-column quick import format
        col_indexes = {
            "product_type": 0,
            "parent_id": 1,
            "title": 2,
            "brand": 3,
            "category": 4,
            "tags": 5,
            "base_price_usd": 6,
            "fixed_price_irr": 7,
            "custom_margin": 8,
            "custom_fee": 9,
            "wholesale_price_usd": 10,
            "wholesale_price_irr": 11,
            "min_wholesale_quantity": 12,
            "stock_quantity": 13,
            "low_stock_threshold": 14,
            "description": 15,
        }

    def get_val(row, field_name, default=None):
        idx = col_indexes.get(field_name)
        if idx is not None and idx < len(row):
            v = row[idx]
            return v if v is not None else default
        return default

    def _to_float(v):
        if v is None:
            return None
        s = str(v).strip()
        if not s or s in ("—", "-", "None", "null"):
            return None
        persian_digits = "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩"
        english_digits = "01234567890123456789"
        trans = str.maketrans(persian_digits, english_digits)
        s = s.translate(trans)
        s = s.replace("$", "").replace("٪", "").replace("%", "").strip()
        if "," in s and "." not in s and re.search(r"^\d+,\d{1,2}$", s):
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")
        try:
            return float(s)
        except ValueError:
            return None

    def _to_int(v):
        f = _to_float(v)
        return int(f) if f is not None else None

    for idx, row in enumerate(rows[1:], start=2):
        if not row or not any(row):
            continue

        try:
            raw_title = str(get_val(row, "title") or "").strip()
            if not raw_title:
                continue

            raw_type = get_val(row, "product_type")
            p_type = "simple"
            raw_t_lower = str(raw_type or "").strip().lower()
            if (
                "var" in raw_t_lower
                or "تنوع" in raw_t_lower
                or "مشخصه" in raw_t_lower
                or "فرزند" in raw_t_lower
                or "↳" in raw_title
                or raw_title.startswith("تنوع:")
            ):
                p_type = "variation"
            elif "متغیر" in raw_t_lower or "مدل" in raw_t_lower:
                p_type = "variable"

            title = re.sub(r"^↳\s*تنوع:\s*", "", raw_title).strip()

            brand = str(get_val(row, "brand")).strip() if get_val(row, "brand") else None
            if brand in ("—", "-", "None"):
                brand = None
            if brand:
                brand = brand[:128]

            cat_name = (
                str(get_val(row, "category")).strip() if get_val(row, "category") else None
            )
            if cat_name in ("—", "-", "None", "عمومی"):
                cat_name = None
            if cat_name:
                cat_name = cat_name[:128]

            tags = str(get_val(row, "tags")).strip() if get_val(row, "tags") else None
            if tags in ("—", "-", "None"):
                tags = None
            if tags:
                tags = tags[:255]

            base_usd = _to_float(get_val(row, "base_price_usd"))
            fixed_irr = _to_int(get_val(row, "fixed_price_irr"))
            current_irr = _to_int(get_val(row, "current_price_irr"))
            custom_mrg = _to_float(get_val(row, "custom_margin"))
            custom_fee = _to_int(get_val(row, "custom_fee"))
            ws_usd = _to_float(get_val(row, "wholesale_price_usd"))
            ws_irr = _to_int(get_val(row, "wholesale_price_irr"))
            min_ws_qty = _to_int(get_val(row, "min_wholesale_quantity")) or 1
            stock_qty = _to_int(get_val(row, "stock_quantity"))
            if stock_qty is None:
                stock_qty = 10
            low_stock = _to_int(get_val(row, "low_stock_threshold")) or 3
            description = (
                str(get_val(row, "description")).strip()
                if get_val(row, "description")
                else None
            )

            raw_active = get_val(row, "is_active")
            is_active = True
            if raw_active is not None:
                s_act = str(raw_active).strip().lower()
                if s_act in ("غیرفعال", "غیر فعال", "false", "0", "no", "inactive", "خاموش"):
                    is_active = False

            wc_pid = _to_int(get_val(row, "wc_product_id"))
            row_id = _to_int(get_val(row, "id"))

            eff_mrg = custom_mrg if custom_mrg is not None else global_margin
            eff_fee = float(custom_fee) if custom_fee is not None else global_fee

            # Resolve Category
            cat_id = None
            if cat_name:
                cat_res = await db.execute(
                    select(Category).where(Category.name == cat_name)
                )
                cat = cat_res.scalar_one_or_none()
                if not cat:
                    cat = Category(name=cat_name)
                    db.add(cat)
                    await db.flush()
                cat_id = cat.id

            if p_type == "variation":
                p_parent_id = _to_int(get_val(row, "parent_id"))
                target_prod = None
                if p_parent_id:
                    target_prod = (
                        id_map.get(p_parent_id)
                        or id_map.get(str(p_parent_id))
                        or (await db.get(Product, p_parent_id))
                    )
                if not target_prod:
                    target_prod = last_variable_product

                if target_prod:
                    target_prod.product_type = "variable"
                    if fixed_irr and fixed_irr > 0:
                        v_price = fixed_irr
                    elif base_usd and base_usd > 0:
                        v_price = compute_toman_price(
                            base_usd, usd_rate, eff_mrg, eff_fee, margin_mode=margin_mode
                        )
                    elif current_irr and current_irr > 0:
                        v_price = current_irr
                    else:
                        v_price = target_prod.current_price_irr

                    if not ws_irr and ws_usd and ws_usd > 0:
                        ws_irr = compute_toman_price(
                            ws_usd, usd_rate, min(eff_mrg, 5.0), 0, margin_mode=margin_mode
                        )

                    # Update if variation with this title already exists on target_prod
                    existing_var = None
                    for existing_v in target_prod.variations:
                        if existing_v.title == title:
                            existing_var = existing_v
                            break

                    if existing_var:
                        existing_var.base_price_usd = base_usd
                        existing_var.fixed_price_irr = fixed_irr
                        existing_var.current_price_irr = v_price
                        existing_var.custom_margin_percent = custom_mrg
                        existing_var.custom_fixed_fee = custom_fee
                        existing_var.wholesale_price_usd = ws_usd
                        existing_var.wholesale_price_irr = ws_irr
                        existing_var.min_wholesale_quantity = max(1, min_ws_qty or 1)
                        existing_var.stock_quantity = max(0, stock_qty or 0)
                        existing_var.is_active = is_active
                    else:
                        var = ProductVariation(
                            product_id=target_prod.id,
                            title=title,
                            base_price_usd=base_usd,
                            fixed_price_irr=fixed_irr,
                            current_price_irr=v_price,
                            custom_margin_percent=custom_mrg,
                            custom_fixed_fee=custom_fee,
                            wholesale_price_usd=ws_usd,
                            wholesale_price_irr=ws_irr,
                            min_wholesale_quantity=max(1, min_ws_qty or 1),
                            stock_quantity=max(0, stock_qty or 0),
                            is_active=is_active,
                        )
                        db.add(var)
                        created_count += 1
            else:
                # Simple or Variable Parent
                if fixed_irr and fixed_irr > 0:
                    p_price = fixed_irr
                elif base_usd and base_usd > 0:
                    p_price = compute_toman_price(
                        base_usd, usd_rate, eff_mrg, eff_fee, margin_mode=margin_mode
                    )
                elif current_irr and current_irr > 0:
                    p_price = current_irr
                else:
                    p_price = 0

                if not ws_irr and ws_usd and ws_usd > 0:
                    ws_irr = compute_toman_price(
                        ws_usd, usd_rate, min(eff_mrg, 5.0), 0, margin_mode=margin_mode
                    )

                # Image resolution
                resolved_image_url = None
                raw_img = get_val(row, "image_url")
                if (
                    raw_img
                    and str(raw_img).strip()
                    and str(raw_img).strip() not in ("—", "-", "None")
                ):
                    img_str = str(raw_img).strip()
                    if img_str.startswith("http://") or img_str.startswith("https://"):
                        resolved_image_url = img_str
                    else:
                        try:
                            local_p = resolve_product_image_path(img_str)
                            if local_p and local_p.is_file():
                                resolved_image_url = f"/uploads/products/{local_p.name}"
                            else:
                                resolved_image_url = img_str
                        except Exception:
                            resolved_image_url = img_str

                # Check embedded drawing in Excel if image not found on disk/url
                if not resolved_image_url and idx in embedded_images_by_row:
                    try:
                        im = embedded_images_by_row[idx]
                        img_bytes = im._data()
                        if img_bytes:
                            ext = ".png"
                            if img_bytes.startswith(b"\xff\xd8\xff"):
                                ext = ".jpg"
                            elif img_bytes.startswith(b"\x89PNG"):
                                ext = ".png"
                            elif (
                                img_bytes.startswith(b"RIFF") and b"WEBP" in img_bytes[:16]
                            ):
                                ext = ".webp"
                            unique_name = f"restored_{uuid.uuid4().hex[:8]}{ext}"
                            save_path = settings.UPLOAD_DIR / "products" / unique_name
                            save_path.parent.mkdir(parents=True, exist_ok=True)
                            with open(save_path, "wb") as f_img:
                                f_img.write(img_bytes)
                            resolved_image_url = f"/uploads/products/{unique_name}"
                    except Exception as e:
                        logger.warning(
                            f"Could not extract embedded Excel image for row {idx}: {e}"
                        )

                prod = None

                # Check for existing product only among records that existed BEFORE this import run
                if row_id and (row_id in initial_existing_db_ids) and (row_id not in updated_in_this_run):
                    prod = await db.get(Product, row_id)
                    if prod:
                        updated_in_this_run.add(row_id)
                elif wc_pid and (wc_pid in initial_wc_map) and (initial_wc_map[wc_pid] not in updated_in_this_run):
                    prod = await db.get(Product, initial_wc_map[wc_pid])
                    if prod:
                        updated_in_this_run.add(prod.id)

                if prod:
                    # Update existing product
                    prod.title = title
                    if brand is not None:
                        prod.brand = brand
                    if cat_id is not None:
                        prod.category_id = cat_id
                    if tags is not None:
                        prod.tags = tags
                    prod.product_type = p_type
                    if base_usd is not None:
                        prod.base_price_usd = base_usd
                    if fixed_irr is not None:
                        prod.fixed_price_irr = fixed_irr
                    if p_price:
                        prod.current_price_irr = p_price
                    if custom_mrg is not None:
                        prod.custom_margin_percent = custom_mrg
                    if custom_fee is not None:
                        prod.custom_fixed_fee = custom_fee
                    if ws_usd is not None:
                        prod.wholesale_price_usd = ws_usd
                    if ws_irr is not None:
                        prod.wholesale_price_irr = ws_irr
                    if min_ws_qty is not None:
                        prod.min_wholesale_quantity = max(1, min_ws_qty)
                    if stock_qty is not None:
                        prod.stock_quantity = max(0, stock_qty)
                    if low_stock is not None:
                        prod.low_stock_threshold = max(1, low_stock)
                    if description:
                        prod.description = sanitize_html_rich(description)
                    if resolved_image_url:
                        prod.image_url = resolved_image_url
                    prod.is_active = is_active
                    if wc_pid:
                        res_wc = await db.execute(
                            select(Product.id).where(Product.wc_product_id == wc_pid)
                        )
                        existing_pid = res_wc.scalar_one_or_none()
                        if not existing_pid or existing_pid == prod.id:
                            prod.wc_product_id = wc_pid
                    updated_count += 1
                else:
                    # Create brand new product
                    target_id = (
                        row_id
                        if (
                            row_id
                            and row_id not in initial_existing_db_ids
                            and row_id not in created_in_this_run
                        )
                        else None
                    )
                    prod = Product(
                        id=target_id,
                        title=title,
                        brand=brand,
                        category_id=cat_id,
                        tags=tags,
                        product_type=p_type,
                        base_price_usd=base_usd,
                        fixed_price_irr=fixed_irr,
                        current_price_irr=p_price,
                        custom_margin_percent=custom_mrg,
                        custom_fixed_fee=custom_fee,
                        wholesale_price_usd=ws_usd,
                        wholesale_price_irr=ws_irr,
                        min_wholesale_quantity=max(1, min_ws_qty or 1),
                        stock_quantity=max(0, stock_qty or 0),
                        low_stock_threshold=max(1, low_stock or 3),
                        description=sanitize_html_rich(description)
                        if description
                        else None,
                        image_url=resolved_image_url,
                        is_active=is_active,
                    )
                    if wc_pid:
                        res_wc = await db.execute(
                            select(Product.id).where(Product.wc_product_id == wc_pid)
                        )
                        existing_pid = res_wc.scalar_one_or_none()
                        if not existing_pid:
                            prod.wc_product_id = wc_pid
                    db.add(prod)
                    await db.flush()
                    created_in_this_run.add(prod.id)
                    created_count += 1

                if row_id:
                    id_map[row_id] = prod
                    id_map[str(row_id)] = prod
                id_map[prod.id] = prod
                id_map[str(prod.id)] = prod

                if prod and resolved_image_url and (resolved_image_url.startswith("http://") or resolved_image_url.startswith("https://")):
                    external_image_tasks.append((prod.id, resolved_image_url))

                if p_type == "variable":
                    last_variable_product = prod

        except Exception as row_err:
            logger.error(f"Error importing row #{idx}: {row_err}")
            continue

    await db.commit()
    await cache_delete("webapp_bootstrap_global")

    if external_image_tasks:
        background_tasks.add_task(download_external_images_in_background, external_image_tasks)

    return RedirectResponse("/admin/products", status_code=status.HTTP_302_FOUND)


@router.post("/variations/{variation_id}/delete")
async def delete_variation(
    variation_id: int,
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    var = await db.get(ProductVariation, variation_id)
    if var:
        prod = await db.get(Product, var.product_id)
        if var.wc_variation_id and prod and prod.wc_product_id:
            try:
                from app.services.woocommerce import get_wc_config, delete_wc_variation

                wc_conf = await get_wc_config(db)
                if wc_conf.get("enabled"):
                    await delete_wc_variation(
                        prod.wc_product_id, var.wc_variation_id, db
                    )
            except Exception:
                pass

        await db.delete(var)
        await db.commit()

        if prod:
            try:
                from app.services.woocommerce import get_wc_config, push_product_to_wc

                wc_conf = await get_wc_config(db)
                if wc_conf.get("enabled"):
                    await push_product_to_wc(db, prod)
            except Exception:
                pass

    await cache_delete("webapp_bootstrap_global")
    return RedirectResponse("/admin/products", status_code=status.HTTP_302_FOUND)


@router.post("/categories/add")
async def add_category(
    name: str = Form(...),
    description: Optional[str] = Form(None),
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    cat = Category(name=name.strip(), description=description)
    db.add(cat)
    await db.commit()
    await cache_delete("webapp_bootstrap_global")
    return RedirectResponse("/admin/products", status_code=status.HTTP_302_FOUND)


@router.post("/products/{product_id}/toggle")
async def toggle_product(
    product_id: int,
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    prod = await db.get(Product, product_id)
    if prod:
        prod.is_active = not prod.is_active
        await db.commit()
        await cache_delete("webapp_bootstrap_global")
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
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    prod = await db.get(Product, product_id)
    if prod:
        wc_id = prod.wc_product_id

        # 1. Nullify OrderItem references to keep order history intact
        await db.execute(
            update(OrderItem)
            .where(OrderItem.product_id == product_id)
            .values(product_id=None)
        )
        res_v = await db.execute(
            select(ProductVariation.id).where(ProductVariation.product_id == product_id)
        )
        var_ids = res_v.scalars().all()
        if var_ids:
            await db.execute(
                update(OrderItem)
                .where(OrderItem.variation_id.in_(var_ids))
                .values(variation_id=None)
            )
            await db.execute(
                delete(ProductVariation).where(ProductVariation.product_id == product_id)
            )

        # 2. Clean up wishlist & reviews
        await db.execute(
            delete(WishlistItem).where(WishlistItem.product_id == product_id)
        )
        await db.execute(
            delete(Review).where(Review.product_id == product_id)
        )

        # 3. Delete product and commit immediately
        await db.delete(prod)
        await db.commit()
        await cache_delete("webapp_bootstrap_global")

        # 4. Offload WooCommerce deletion to background task
        if wc_id:
            try:
                from app.services.woocommerce import delete_wc_product
                asyncio.create_task(delete_wc_product(wc_id))
            except Exception as e:
                logger.error(f"Failed to schedule WooCommerce product delete: {e}")

    return RedirectResponse("/admin/products", status_code=status.HTTP_302_FOUND)


# ---------------------------------------------------------
# Flash Sale & Countdown Management Endpoints
# ---------------------------------------------------------


class FlashSaleQuickUpdateSchema(BaseModel):
    product_id: int
    compare_at_price_irr: Optional[int] = None
    discounted_price_irr: Optional[int] = None
    special_sale_until: Optional[str] = None
    sale_starts_at: Optional[str] = None
    remove_sale: Optional[bool] = False


class FlashSaleBulkApplySchema(BaseModel):
    product_ids: List[int]
    discount_percent: Optional[int] = None  # e.g. 20 for 20%
    special_sale_until: Optional[str] = None
    sale_starts_at: Optional[str] = None
    remove_sale: Optional[bool] = False


@router.get("/products/flash-sale/data")
async def get_flash_sale_data(
    admin: AdminUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not (admin.has_permission("products") or admin.has_permission("products_view")):
        raise HTTPException(status_code=403, detail="دسترسی غیرمجاز")

    res = await db.execute(
        select(Product)
        .options(selectinload(Product.category))
        .where(
            or_(
                Product.compare_at_price_irr.isnot(None),
                Product.special_sale_until.isnot(None),
                Product.sale_starts_at.isnot(None),
            )
        )
        .order_by(desc(Product.id))
    )
    items = res.scalars().all()
    results = []
    for it in items:
        results.append(
            {
                "id": it.id,
                "title": it.title,
                "category": it.category.name if it.category else "عمومی",
                "image_url": it.image_url or "",
                "compare_at_price_irr": it.compare_at_price_irr,
                "current_price_irr": it.current_price_irr,
                "discount_percent": it.discount_percent,
                "special_sale_until": it.special_sale_until.strftime("%Y-%m-%dT%H:%M")
                if it.special_sale_until
                else "",
                "sale_starts_at": it.sale_starts_at.strftime("%Y-%m-%dT%H:%M")
                if it.sale_starts_at
                else "",
                "is_sale_upcoming": it.is_sale_upcoming,
                "is_special_sale_active": it.is_special_sale_active,
            }
        )
    return JSONResponse({"items": results})


@router.post("/products/flash-sale/quick-save")
async def flash_sale_quick_save(
    payload: FlashSaleQuickUpdateSchema,
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    prod = await db.get(Product, payload.product_id)
    if not prod:
        raise HTTPException(status_code=404, detail="محصول یافت نشد")

    if payload.remove_sale:
        if (
            prod.compare_at_price_irr
            and prod.compare_at_price_irr > prod.current_price_irr
        ):
            prod.current_price_irr = prod.compare_at_price_irr
            prod.fixed_price_irr = prod.compare_at_price_irr
        prod.compare_at_price_irr = None
        prod.special_sale_until = None
        prod.sale_starts_at = None
    else:
        if (
            payload.compare_at_price_irr is not None
            and payload.compare_at_price_irr > 0
        ):
            prod.compare_at_price_irr = payload.compare_at_price_irr
        if (
            payload.discounted_price_irr is not None
            and payload.discounted_price_irr > 0
        ):
            prod.current_price_irr = payload.discounted_price_irr
            prod.fixed_price_irr = payload.discounted_price_irr
        if payload.special_sale_until is not None:
            prod.special_sale_until = parse_form_datetime(payload.special_sale_until)
        if payload.sale_starts_at is not None:
            prod.sale_starts_at = parse_form_datetime(payload.sale_starts_at)

    await db.commit()
    await cache_delete("webapp_bootstrap_global")
    return JSONResponse(
        {"success": True, "message": "تنظیمات حراجی با موفقیت اعمال گردید"}
    )


@router.post("/products/flash-sale/bulk-apply")
async def flash_sale_bulk_apply(
    payload: FlashSaleBulkApplySchema,
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    if not payload.product_ids:
        raise HTTPException(status_code=400, detail="هیچ محصولی انتخاب نشده است")

    res = await db.execute(select(Product).where(Product.id.in_(payload.product_ids)))
    products = res.scalars().all()

    special_dt = (
        parse_form_datetime(payload.special_sale_until)
        if payload.special_sale_until
        else None
    )
    launch_dt = (
        parse_form_datetime(payload.sale_starts_at)
        if payload.sale_starts_at
        else None
    )

    count = 0
    for prod in products:
        if payload.remove_sale:
            if (
                prod.compare_at_price_irr
                and prod.compare_at_price_irr > prod.current_price_irr
            ):
                prod.current_price_irr = prod.compare_at_price_irr
                prod.fixed_price_irr = prod.compare_at_price_irr
            prod.compare_at_price_irr = None
            prod.special_sale_until = None
            prod.sale_starts_at = None
        else:
            if payload.discount_percent and payload.discount_percent > 0:
                pct = min(99, max(1, payload.discount_percent))
                orig_price = (
                    prod.compare_at_price_irr
                    if (
                        prod.compare_at_price_irr
                        and prod.compare_at_price_irr > prod.current_price_irr
                    )
                    else (prod.current_price_irr or 0)
                )
                if orig_price > 0:
                    new_price = int(orig_price * (1 - (pct / 100.0)))
                    prod.compare_at_price_irr = orig_price
                    prod.current_price_irr = new_price
                    prod.fixed_price_irr = new_price

            if payload.special_sale_until is not None:
                prod.special_sale_until = special_dt
            if payload.sale_starts_at is not None:
                prod.sale_starts_at = launch_dt

        count += 1

    await db.commit()
    await cache_delete("webapp_bootstrap_global")
    return JSONResponse(
        {
            "success": True,
            "count": count,
            "message": f"تنظیمات حراجی روی {count} کالا اعمال شد",
        }
    )


@router.get("/products/{product_id}/data")
async def get_product_data(
    product_id: int,
    admin: AdminUser = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if not (admin.has_permission("products") or admin.has_permission("products_view")):
        raise HTTPException(status_code=403, detail="دسترسی غیرمجاز")

    res = await db.execute(
        select(Product)
        .options(selectinload(Product.category), selectinload(Product.variations))
        .where(Product.id == product_id)
    )
    prod = res.scalar_one_or_none()
    if not prod:
        raise HTTPException(status_code=404, detail="محصول یافت نشد")

    return JSONResponse(
        {
            "id": prod.id,
            "title": prod.title,
            "brand": prod.brand or "",
            "tags": prod.tags or "",
            "category_id": prod.category_id,
            "product_type": prod.product_type,
            "base_price_usd": prod.base_price_usd,
            "fixed_price_irr": prod.fixed_price_irr,
            "current_price_irr": prod.current_price_irr,
            "compare_at_price_irr": prod.compare_at_price_irr,
            "special_sale_until": prod.special_sale_until.strftime("%Y-%m-%dT%H:%M")
            if prod.special_sale_until
            else "",
            "sale_starts_at": prod.sale_starts_at.strftime("%Y-%m-%dT%H:%M")
            if prod.sale_starts_at
            else "",
            "discount_percent": prod.discount_percent,
            "has_discount": prod.has_discount,
            "is_sale_upcoming": prod.is_sale_upcoming,
            "is_special_sale_active": prod.is_special_sale_active,
            "custom_margin_percent": prod.custom_margin_percent,
            "custom_fixed_fee": prod.custom_fixed_fee,
            "wholesale_price_usd": prod.wholesale_price_usd,
            "wholesale_price_irr": prod.wholesale_price_irr,
            "visitor_price_usd": prod.visitor_price_usd,
            "visitor_price_irr": prod.visitor_price_irr,
            "min_wholesale_quantity": prod.min_wholesale_quantity,
            "stock_quantity": prod.stock_quantity,
            "low_stock_threshold": prod.low_stock_threshold,
            "description": prod.description or "",
            "image_url": prod.image_url or "",
            "is_active": prod.is_active,
            "is_catalog": bool(getattr(prod, "is_catalog", False)),
            "variations": prod.variations_dict,
        }
    )


@router.post("/products/{product_id}/edit")
async def edit_product(
    product_id: int,
    title: str = Form(...),
    brand: Optional[str] = Form(None),
    tags: Optional[str] = Form(None),
    category_id: Optional[int] = Form(None),
    product_type: str = Form("simple"),
    base_price_usd: Optional[float] = Form(None),
    fixed_price_irr: Optional[int] = Form(None),
    compare_at_price_irr: Optional[int] = Form(None),
    special_sale_until: Optional[str] = Form(None),
    sale_starts_at: Optional[str] = Form(None),
    custom_margin_percent: Optional[float] = Form(None),
    custom_fixed_fee: Optional[int] = Form(None),
    wholesale_price_usd: Optional[float] = Form(None),
    wholesale_price_irr: Optional[int] = Form(None),
    visitor_price_usd: Optional[float] = Form(None),
    visitor_price_irr: Optional[int] = Form(None),
    min_wholesale_quantity: int = Form(1),
    stock_quantity: int = Form(10),
    low_stock_threshold: int = Form(3),
    description: Optional[str] = Form(None),
    is_active: str = Form("true"),
    is_catalog: Optional[str] = Form(None),
    image: Optional[UploadFile] = File(None),
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    prod = await db.get(Product, product_id)
    if not prod:
        raise HTTPException(status_code=404, detail="محصول یافت نشد")

    # Handle image upload if provided
    image_uploaded = False
    if image and image.filename:
        image_uploaded = True
        content = await image.read()
        if not is_valid_image(content):
            raise HTTPException(
                status_code=400,
                detail="فرمت تصویر نامعتبر است. تنها تصاویر JPEG، PNG و WEBP مجاز هستند.",
            )
        ext = os.path.splitext(image.filename)[1].lower()
        if ext not in [".jpg", ".jpeg", ".png", ".webp"]:
            ext = ".jpg"
        unique_name = f"prod_{uuid.uuid4().hex[:8]}{ext}"
        save_path = settings.UPLOAD_DIR / "products" / unique_name
        async with aiofiles.open(save_path, "wb") as f:
            await f.write(content)
        prod.image_url = str(save_path)

    usd_rate, global_margin, global_fee = await get_pricing_config(db)
    margin_mode = await get_setting_value(db, "margin_mode", "MARKUP")

    p_margin = (
        custom_margin_percent if custom_margin_percent is not None else global_margin
    )
    p_fee = float(custom_fixed_fee) if custom_fixed_fee is not None else global_fee

    # Calculate retail price
    if fixed_price_irr and fixed_price_irr > 0:
        current_price = fixed_price_irr
    elif base_price_usd and base_price_usd > 0:
        current_price = compute_toman_price(
            usd_price=base_price_usd,
            dollar_rate=usd_rate,
            margin_percent=p_margin,
            fixed_fee=p_fee,
            margin_mode=margin_mode,
        )
    else:
        current_price = 0

    # Calculate wholesale price
    final_wholesale_irr = wholesale_price_irr
    if not final_wholesale_irr and wholesale_price_usd and wholesale_price_usd > 0:
        final_wholesale_irr = compute_toman_price(
            usd_price=wholesale_price_usd,
            dollar_rate=usd_rate,
            margin_percent=min(p_margin, 5.0),
            fixed_fee=0,
            margin_mode=margin_mode,
        )

    # Calculate visitor price
    final_visitor_irr = visitor_price_irr
    if not final_visitor_irr and visitor_price_usd and visitor_price_usd > 0:
        final_visitor_irr = compute_toman_price(
            usd_price=visitor_price_usd,
            dollar_rate=usd_rate,
            margin_percent=min(p_margin, 5.0),
            fixed_fee=0,
            margin_mode=margin_mode,
        )

    prod.title = title.strip()
    prod.brand = brand.strip() if brand and brand.strip() else None
    prod.tags = tags.strip() if tags and tags.strip() else None
    prod.category_id = category_id if category_id and category_id > 0 else None
    prod.product_type = product_type
    prod.base_price_usd = (
        base_price_usd if base_price_usd and base_price_usd > 0 else None
    )
    prod.fixed_price_irr = (
        fixed_price_irr if fixed_price_irr and fixed_price_irr > 0 else None
    )
    prod.current_price_irr = current_price
    prod.compare_at_price_irr = (
        compare_at_price_irr
        if compare_at_price_irr and compare_at_price_irr > 0
        else None
    )
    prod.special_sale_until = parse_form_datetime(special_sale_until)
    prod.sale_starts_at = parse_form_datetime(sale_starts_at)
    prod.custom_margin_percent = custom_margin_percent
    prod.custom_fixed_fee = custom_fixed_fee
    prod.wholesale_price_usd = wholesale_price_usd
    prod.wholesale_price_irr = final_wholesale_irr
    prod.visitor_price_usd = visitor_price_usd
    prod.visitor_price_irr = final_visitor_irr
    prod.min_wholesale_quantity = max(1, min_wholesale_quantity)
    prod.stock_quantity = max(0, stock_quantity)
    prod.low_stock_threshold = max(1, low_stock_threshold)
    from app.utils.security import sanitize_html_rich

    prod.description = sanitize_html_rich(description)
    prod.is_active = str(is_active).lower() in ["true", "1", "on"]
    prod.is_catalog = str(is_catalog).lower() in ["true", "1", "on"]

    await db.commit()

    # Bi-directional sync: push updated product to WooCommerce
    try:
        from app.services.woocommerce import get_wc_config, push_product_to_wc

        wc_conf = await get_wc_config(db)
        if wc_conf.get("enabled"):
            await push_product_to_wc(db, prod, force_images=image_uploaded)
    except Exception:
        pass

    await cache_delete("webapp_bootstrap_global")
    return RedirectResponse("/admin/products", status_code=status.HTTP_302_FOUND)



class BulkProductActionRequest(BaseModel):
    action: Literal[
        "delete", "adjust_price", "toggle_status", "change_category", "set_catalog"
    ]
    product_ids: List[int]
    percent: Optional[float] = None
    price_target: Optional[str] = "base_currency"  # 'base_currency', 'toman', 'both'
    include_variations: bool = True
    status: Optional[str] = None  # 'active', 'inactive'
    category_id: Optional[int] = None
    is_catalog: Optional[bool] = None


@router.post("/products/bulk-action")
async def bulk_product_action(
    payload: BulkProductActionRequest,
    admin: AdminUser = Depends(require_permission("products")),
    db: AsyncSession = Depends(get_db),
):
    """
    Executes bulk operations on selected products:
    - delete: removes products and associated variations
    - adjust_price: increases or decreases prices by percentage (+/- n%)
    - toggle_status: activates or deactivates products in bulk
    - change_category: moves products to a new category
    """
    if not payload.product_ids:
        raise HTTPException(status_code=400, detail="هیچ محصولی انتخاب نشده است.")

    # Unique list of IDs
    unique_ids = list(dict.fromkeys(payload.product_ids))

    res = await db.execute(
        select(Product)
        .options(selectinload(Product.variations))
        .where(Product.id.in_(unique_ids))
    )
    products = res.scalars().all()
    if not products:
        raise HTTPException(status_code=404, detail="کالاهای انتخاب شده یافت نشدند.")

    count = len(products)

    if payload.action == "delete":
        # 1. Collect WooCommerce IDs to delete in background
        wc_product_ids = [
            prod.wc_product_id for prod in products if prod.wc_product_id
        ]

        # 2. Collect all variation IDs
        all_variation_ids = [
            v.id for prod in products for v in prod.variations if v.id
        ]

        # 3. Clean up OrderItem foreign keys to preserve order history and prevent integrity errors
        await db.execute(
            update(OrderItem)
            .where(OrderItem.product_id.in_(unique_ids))
            .values(product_id=None)
        )
        if all_variation_ids:
            await db.execute(
                update(OrderItem)
                .where(OrderItem.variation_id.in_(all_variation_ids))
                .values(variation_id=None)
            )

        # 4. Clean up related records (Wishlist, Review, Variations)
        await db.execute(
            delete(WishlistItem).where(WishlistItem.product_id.in_(unique_ids))
        )
        await db.execute(
            delete(Review).where(Review.product_id.in_(unique_ids))
        )
        await db.execute(
            delete(ProductVariation).where(ProductVariation.product_id.in_(unique_ids))
        )

        # 5. Delete products
        await db.execute(
            delete(Product).where(Product.id.in_(unique_ids))
        )

        # 6. Commit immediately to release database locks & complete local deletion in milliseconds
        await db.commit()
        await cache_delete("webapp_bootstrap_global")

        # 7. Offload WooCommerce deletion to background task so admin UI never hangs or times out
        if wc_product_ids:
            try:
                from app.services.woocommerce import delete_wc_products_batch
                asyncio.create_task(delete_wc_products_batch(wc_product_ids))
            except Exception as bg_err:
                logger.error(f"Failed to start WooCommerce background bulk delete: {bg_err}")

        return {
            "success": True,
            "message": f"تعداد {count} کالا با موفقیت حذف گردیدند.",
            "affected_count": count,
        }

    elif payload.action == "adjust_price":
        if payload.percent is None:
            raise HTTPException(
                status_code=400, detail="درصد تغییر قیمت مشخص نشده است."
            )

        factor = 1.0 + (payload.percent / 100.0)
        pricing_conf = await get_extended_pricing_config(db)
        effective_rate = pricing_conf["effective_rate"]
        global_margin = pricing_conf["margin_percent"]
        global_fee = pricing_conf["fixed_fee"]
        margin_mode = pricing_conf["margin_mode"]
        margin_scope = pricing_conf["margin_scope"]

        for prod in products:
            p_margin = (
                prod.custom_margin_percent
                if (
                    margin_scope == "PER_PRODUCT"
                    and prod.custom_margin_percent is not None
                )
                else global_margin
            )
            p_fee = (
                float(prod.custom_fixed_fee)
                if (margin_scope == "PER_PRODUCT" and prod.custom_fixed_fee is not None)
                else global_fee
            )

            # 1. Adjust Base Currency Price
            if payload.price_target in ("base_currency", "both"):
                if prod.base_price_usd and prod.base_price_usd > 0:
                    prod.base_price_usd = round(prod.base_price_usd * factor, 2)
                    prod.current_price_irr = compute_toman_price(
                        usd_price=prod.base_price_usd,
                        dollar_rate=effective_rate,
                        margin_percent=p_margin,
                        fixed_fee=p_fee,
                        margin_mode=margin_mode,
                    )
                if prod.wholesale_price_usd and prod.wholesale_price_usd > 0:
                    prod.wholesale_price_usd = round(
                        prod.wholesale_price_usd * factor, 2
                    )
                    prod.wholesale_price_irr = compute_toman_price(
                        usd_price=prod.wholesale_price_usd,
                        dollar_rate=effective_rate,
                        margin_percent=min(p_margin, 5.0),
                        fixed_fee=0,
                        margin_mode=margin_mode,
                    )

            # 2. Adjust Toman Price directly
            elif payload.price_target == "toman":
                if prod.current_price_irr and prod.current_price_irr > 0:
                    raw_new = prod.current_price_irr * factor
                    prod.current_price_irr = int(round(raw_new / 1000.0) * 1000)

                if prod.wholesale_price_irr and prod.wholesale_price_irr > 0:
                    raw_ws = prod.wholesale_price_irr * factor
                    prod.wholesale_price_irr = int(round(raw_ws / 1000.0) * 1000)

            # 3. Variations
            if payload.include_variations and prod.variations:
                for v in prod.variations:
                    v_margin = (
                        v.custom_margin_percent
                        if (
                            margin_scope == "PER_PRODUCT"
                            and v.custom_margin_percent is not None
                        )
                        else global_margin
                    )
                    v_fee = (
                        float(v.custom_fixed_fee)
                        if (
                            margin_scope == "PER_PRODUCT"
                            and v.custom_fixed_fee is not None
                        )
                        else global_fee
                    )

                    if payload.price_target in ("base_currency", "both"):
                        if v.base_price_usd and v.base_price_usd > 0:
                            v.base_price_usd = round(v.base_price_usd * factor, 2)
                            v.current_price_irr = compute_toman_price(
                                usd_price=v.base_price_usd,
                                dollar_rate=effective_rate,
                                margin_percent=v_margin,
                                fixed_fee=v_fee,
                                margin_mode=margin_mode,
                            )
                        if v.wholesale_price_usd and v.wholesale_price_usd > 0:
                            v.wholesale_price_usd = round(
                                v.wholesale_price_usd * factor, 2
                            )
                            v.wholesale_price_irr = compute_toman_price(
                                usd_price=v.wholesale_price_usd,
                                dollar_rate=effective_rate,
                                margin_percent=min(v_margin, 5.0),
                                fixed_fee=0,
                                margin_mode=margin_mode,
                            )
                    elif payload.price_target == "toman":
                        if v.current_price_irr and v.current_price_irr > 0:
                            v.current_price_irr = int(
                                round(v.current_price_irr * factor / 1000.0) * 1000
                            )
                        if v.wholesale_price_irr and v.wholesale_price_irr > 0:
                            v.wholesale_price_irr = int(
                                round(v.wholesale_price_irr * factor / 1000.0) * 1000
                            )

        await db.commit()
        await cache_delete("webapp_bootstrap_global")
        try:
            from app.services.woocommerce import get_wc_config, push_prices_to_wc

            wc_conf = await get_wc_config(db)
            if wc_conf.get("enabled"):
                await push_prices_to_wc(db)
        except Exception:
            pass
        direction = "افزایش" if payload.percent >= 0 else "کاهش"
        return {
            "success": True,
            "message": f"قیمت {count} کالا با موفقیت {abs(payload.percent)}٪ {direction} یافت.",
            "affected_count": count,
        }

    elif payload.action == "toggle_status":
        new_status = payload.status == "active"
        for prod in products:
            prod.is_active = new_status
        await db.commit()
        await cache_delete("webapp_bootstrap_global")
        try:
            from app.services.woocommerce import get_wc_config, push_product_to_wc

            wc_conf = await get_wc_config(db)
            if wc_conf.get("enabled"):
                for prod in products:
                    await push_product_to_wc(db, prod)
        except Exception:
            pass
        status_fa = "فعال" if new_status else "غیرفعال"
        return {
            "success": True,
            "message": f"وضعیت {count} کالا به «{status_fa}» تغییر یافت.",
            "affected_count": count,
        }

    elif payload.action == "change_category":
        if not payload.category_id or payload.category_id <= 0:
            raise HTTPException(status_code=400, detail="شناسه دسته‌بندی نامعتبر است.")
        for prod in products:
            prod.category_id = payload.category_id
        await db.commit()
        await cache_delete("webapp_bootstrap_global")
        return {
            "success": True,
            "message": f"دسته‌بندی {count} کالا با موفقیت به‌روزرسانی گردید.",
            "affected_count": count,
        }

    elif payload.action == "set_catalog":
        for prod in products:
            if payload.is_catalog is not None:
                prod.is_catalog = payload.is_catalog
            else:
                prod.is_catalog = not prod.is_catalog
        await db.commit()
        await cache_delete("webapp_bootstrap_global")
        status_txt = (
            "کاتالوگ (استعلام قیمت)" if payload.is_catalog else "فروش آنلاین عادی"
        )
        if payload.is_catalog is None:
            status_txt = "معکوس شد"
        return {
            "success": True,
            "message": f"وضعیت کاتالوگ {count} کالا با موفقیت به «{status_txt}» تغییر یافت.",
            "affected_count": count,
        }

    else:
        raise HTTPException(status_code=400, detail="عملیات درخواستی پشتیبانی نمی‌شود.")
