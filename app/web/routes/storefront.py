import re
import uuid
import hashlib
import logging
from pathlib import Path
from typing import List, Optional
from datetime import datetime, timezone

import aiofiles
import secrets
from fastapi import (
    APIRouter,
    Depends,
    Request,
    Form,
    File,
    UploadFile,
    HTTPException,
    Query,
)
from fastapi.responses import HTMLResponse, Response, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy import func, desc, asc, or_, case
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.config import settings
from app.database import get_db
from app.utils.security import (
    is_valid_image,
    sanitize_text,
    validate_iranian_phone,
    get_client_ip,
    check_rate_limit,
)
from app.models.product import Category, Product, ProductVariation
from app.models.shipping import ShippingMethod
from app.models.user import User, CustomerType
from app.models.order import Order, OrderItem, OrderStatus, infer_delivery_type_from_title
from app.models.coupon import Coupon
from app.models.review import Review
from app.models.wishlist import WishlistItem
from app.services.inventory import check_cart_stock
from app.services.round_robin import get_next_bank_card, get_next_payment_account
from app.services.crypto_gateway import CryptoGatewayService
from app.services.reporting import send_new_order_alert, send_receipt_for_approval
from app.services.storefront_settings import get_storefront_settings
from app.services.seo import (
    persian_slugify,
    clean_description_meta,
    generate_product_schema,
    generate_breadcrumb_schema,
    generate_website_schema,
    generate_organization_schema,
    generate_sitemap_xml,
)
from app.web.middlewares.domain import get_storefront_base_url
from app.bot.bot_instance import bot

logger = logging.getLogger("store_bot.storefront")
router = APIRouter()

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


class StoreCartItem(BaseModel):
    product_id: int
    variation_id: Optional[int] = None
    quantity: int


class StoreOrderRequest(BaseModel):
    customer_name: str
    phone: str
    address: str
    postal_code: Optional[str] = None
    customer_notes: Optional[str] = None
    shipping_method_id: Optional[int] = None
    gateway_type: Optional[str] = "IRANIAN_CARD"
    coupon_code: Optional[str] = None
    referrer_code: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    location_url: Optional[str] = None
    items: List[StoreCartItem]


class StoreReviewRequest(BaseModel):
    product_id: int
    rating: int
    author_name: str
    comment: str


class ValidateCouponRequest(BaseModel):
    code: str
    cart_subtotal: float


async def get_common_context(request: Request, db: AsyncSession) -> dict:
    """Prepare common layout context variables including SEO, dynamic settings, and category trees"""
    base_url = get_storefront_base_url(request)
    sf_cfg = await get_storefront_settings(db)

    # Categories
    cat_res = await db.execute(
        select(Category).where(Category.is_active == True).order_by(Category.name)
    )
    categories = cat_res.scalars().all()

    # Format categories with slugs
    formatted_cats = []
    for c in categories:
        formatted_cats.append(
            {"id": c.id, "name": c.name, "slug": persian_slugify(c.name)}
        )

    # Telegram bot username
    tg_bot_username = ""
    try:
        if bot and bot.token and not bot.token.startswith("1234567890:ABCdef"):
            me = await bot.get_me()
            tg_bot_username = me.username or ""
    except Exception:
        pass

    announcement_enabled = sf_cfg.get("announcement_enabled", "true").lower() in [
        "true",
        "1",
        "yes",
    ]

    # Customer authentication from session cookie
    from app.web.routes.customer_auth import (
        CUSTOMER_COOKIE_NAME,
        verify_customer_session_token,
    )

    current_customer = None
    c_cookie = request.cookies.get(CUSTOMER_COOKIE_NAME)
    if c_cookie:
        c_uid = verify_customer_session_token(c_cookie)
        if c_uid:
            current_customer = await db.get(User, c_uid)
            if current_customer and current_customer.is_blocked:
                current_customer = None

    is_wholesale = current_customer.is_wholesale if current_customer else False
    is_visitor = current_customer.is_visitor if current_customer else False

    return {
        "request": request,
        "base_url": base_url,
        "canonical_url": f"{base_url}{request.url.path}",
        "store_name": sf_cfg.get("store_name", settings.STORE_NAME),
        "store_slogan": sf_cfg.get("store_slogan", ""),
        "store_description": sf_cfg.get(
            "store_description", settings.STORE_DESCRIPTION
        ),
        "store_keywords": sf_cfg.get("store_keywords", ""),
        "store_phone": sf_cfg.get("store_phone", settings.STORE_PHONE),
        "store_address": sf_cfg.get("store_address", settings.STORE_ADDRESS),
        "store_hours": sf_cfg.get("store_hours", ""),
        "telegram_channel": sf_cfg.get("telegram_channel", ""),
        "telegram_support": sf_cfg.get("telegram_support", ""),
        "instagram_id": sf_cfg.get("instagram_id", ""),
        "announcement_enabled": announcement_enabled,
        "announcement_text": sf_cfg.get("announcement_text", ""),
        "announcement_link": sf_cfg.get("announcement_link", ""),
        "footer_about_text": sf_cfg.get("footer_about_text", ""),
        "footer_copyright": sf_cfg.get("footer_copyright", ""),
        "sf_config": sf_cfg,
        "sf": sf_cfg,
        "all_categories": formatted_cats,
        "website_schema": generate_website_schema(base_url),
        "org_schema": generate_organization_schema(base_url),
        "telegram_bot_username": tg_bot_username,
        "telegram_bot_id": settings.telegram_bot_id,
        "current_customer": current_customer,
        "is_wholesale": is_wholesale,
        "is_visitor": is_visitor,
        "current_year": datetime.now(timezone.utc).replace(tzinfo=None).year,
    }


# ==========================================
# 1. Storefront SSR HTML Pages
# ==========================================


@router.get("/", response_class=HTMLResponse)
async def storefront_home(request: Request, db: AsyncSession = Depends(get_db)):
    """Public Storefront Home Page"""
    ctx = await get_common_context(request, db)
    ctx["current_route"] = "home"
    sf = ctx["sf_config"]

    # Dynamic Hero configuration
    ctx["hero_badge"] = sf.get("hero_badge")
    ctx["hero_title"] = sf.get("hero_title")
    ctx["hero_subtitle"] = sf.get("hero_subtitle")
    ctx["hero_cta_primary_text"] = sf.get("hero_cta_primary_text")
    ctx["hero_cta_primary_link"] = sf.get("hero_cta_primary_link")
    ctx["hero_cta_secondary_text"] = sf.get("hero_cta_secondary_text")
    ctx["hero_cta_secondary_link"] = sf.get("hero_cta_secondary_link")
    ctx["hero_image_url"] = sf.get("hero_image_url")

    # Dynamic Value Propositions
    ctx["feature_1_title"] = sf.get("feature_1_title")
    ctx["feature_1_desc"] = sf.get("feature_1_desc")
    ctx["feature_2_title"] = sf.get("feature_2_title")
    ctx["feature_2_desc"] = sf.get("feature_2_desc")
    ctx["feature_3_title"] = sf.get("feature_3_title")
    ctx["feature_3_desc"] = sf.get("feature_3_desc")
    ctx["feature_4_title"] = sf.get("feature_4_title")
    ctx["feature_4_desc"] = sf.get("feature_4_desc")

    has_image = case(
        (
            (Product.image_url.isnot(None)) & (Product.image_url != ""),
            0,
        ),
        else_=1,
    )

    # Featured / Best Sellers (sorted by orders or ID desc)
    feat_res = await db.execute(
        select(Product)
        .options(selectinload(Product.variations), selectinload(Product.category))
        .where(Product.is_active == True)
        .order_by(has_image, desc(Product.id))
        .limit(8)
    )
    featured_products = feat_res.scalars().all()
    for p in featured_products:
        p.slug = persian_slugify(p.title)
        if p.brand:
            p.brand_slug = persian_slugify(p.brand)

    # Latest Products
    latest_res = await db.execute(
        select(Product)
        .options(selectinload(Product.variations), selectinload(Product.category))
        .where(Product.is_active == True)
        .order_by(has_image, desc(Product.created_at))
        .limit(8)
    )
    latest_products = latest_res.scalars().all()
    for p in latest_products:
        p.slug = persian_slugify(p.title)
        if p.brand:
            p.brand_slug = persian_slugify(p.brand)

    # Categories with product counts
    cat_res = await db.execute(
        select(Category.id, Category.name, func.count(Product.id).label("prod_count"))
        .outerjoin(
            Product, (Product.category_id == Category.id) & (Product.is_active == True)
        )
        .where(Category.is_active == True)
        .group_by(Category.id, Category.name)
    )
    cat_rows = cat_res.all()
    home_categories = [
        {
            "id": r[0],
            "name": r[1],
            "slug": persian_slugify(r[1]),
            "products_count": r[2],
        }
        for r in cat_rows
    ]

    # Distinct Brands
    brand_res = await db.execute(
        select(Product.brand)
        .where(Product.is_active == True, Product.brand != None)
        .distinct()
    )
    brands = [
        {"name": b[0], "slug": persian_slugify(b[0])}
        for b in brand_res.all()
        if b[0] and b[0].strip()
    ]

    # Flash Sale / Discounted Products (فروش ویژه و حراج زمان‌دار)
    try:
        sale_res = await db.execute(
            select(Product)
            .options(selectinload(Product.variations), selectinload(Product.category))
            .where(
                Product.is_active == True,
                or_(
                    (Product.compare_at_price_irr > Product.current_price_irr),
                    Product.special_sale_until.isnot(None),
                    Product.sale_starts_at.isnot(None),
                ),
            )
            .order_by(has_image, desc(Product.id))
            .limit(8)
        )
        flash_sale_products = sale_res.scalars().all()
    except Exception as e:
        logger.warning(f"Could not load flash sale products: {e}")
        flash_sale_products = []

    if not flash_sale_products and featured_products:
        flash_sale_products = featured_products[:4]

    for p in flash_sale_products:
        p.slug = persian_slugify(p.title)
        if p.brand:
            p.brand_slug = persian_slugify(p.brand)

    ctx["featured_products"] = featured_products
    ctx["latest_products"] = latest_products
    ctx["flash_sale_products"] = flash_sale_products
    ctx["categories"] = home_categories
    ctx["brands"] = brands

    return templates.TemplateResponse(
        request=request, name="store/home.html", context=ctx
    )


@router.get("/products", response_class=HTMLResponse)
async def storefront_catalog(
    request: Request,
    q: Optional[str] = Query(None),
    category_id: Optional[str] = Query(None),
    brand: Optional[str] = Query(None),
    in_stock: Optional[str] = Query(None),
    sort: str = Query("newest"),
    page: int = Query(1, ge=1),
    db: AsyncSession = Depends(get_db),
):
    """Filterable and Searchable Product Catalog Archive"""
    ctx = await get_common_context(request, db)
    ctx["current_route"] = "products"
    page_size = 20
    # Guard and normalize query parameters (handles direct function invocation safely)
    clean_q = q.strip() if (q and isinstance(q, str)) else None
    clean_category_id = None
    if category_id is not None and not hasattr(category_id, "default"):
        cat_str = str(category_id).strip()
        if cat_str.isdigit():
            clean_category_id = int(cat_str)
    clean_brand = brand.strip() if (brand and isinstance(brand, str)) else None
    clean_in_stock = None
    if in_stock is not None and not hasattr(in_stock, "default"):
        stock_str = str(in_stock).strip()
        if stock_str.isdigit():
            clean_in_stock = int(stock_str)
    clean_sort = sort if isinstance(sort, str) else "newest"
    clean_page = (
        int(page)
        if (isinstance(page, int) or (isinstance(page, str) and str(page).isdigit()))
        else 1
    )

    # Build query
    query = (
        select(Product)
        .options(selectinload(Product.variations), selectinload(Product.category))
        .where(Product.is_active == True)
    )

    # Search filter
    if clean_q:
        search_term = f"%{clean_q}%"
        query = query.where(
            or_(
                Product.title.ilike(search_term),
                Product.description.ilike(search_term),
                Product.brand.ilike(search_term),
                Product.tags.ilike(search_term),
            )
        )

    # Category filter
    current_category = None
    if clean_category_id and clean_category_id > 0:
        query = query.where(Product.category_id == clean_category_id)
        c_res = await db.execute(
            select(Category).where(Category.id == clean_category_id)
        )
        current_category = c_res.scalar_one_or_none()

    # Brand filter
    if clean_brand:
        # Match either exact or slug
        query = query.where(Product.brand == clean_brand)

    # In-stock only filter
    if clean_in_stock and clean_in_stock == 1:
        query = query.where(
            or_(Product.stock_quantity > 0, Product.product_type == "variable")
        )

    # Sorting
    has_image = case(
        (
            (Product.image_url.isnot(None)) & (Product.image_url != ""),
            0,
        ),
        else_=1,
    )
    if clean_sort == "price_asc":
        query = query.order_by(has_image, asc(Product.current_price_irr))
    elif clean_sort == "price_desc":
        query = query.order_by(has_image, desc(Product.current_price_irr))
    elif clean_sort == "popular":
        query = query.order_by(has_image, desc(Product.id))
    else:  # newest
        query = query.order_by(has_image, desc(Product.created_at))

    # Total Count
    count_query = select(func.count()).select_from(query.subquery())
    total_count = (await db.execute(count_query)).scalar() or 0
    total_pages = max(1, (total_count + page_size - 1) // page_size)

    # Pagination slice
    query = query.offset((clean_page - 1) * page_size).limit(page_size)
    prod_res = await db.execute(query)
    products = prod_res.scalars().all()

    for p in products:
        p.slug = persian_slugify(p.title)
        if p.brand:
            p.brand_slug = persian_slugify(p.brand)

    # All Brands with counts
    brand_q = await db.execute(
        select(Product.brand, func.count(Product.id))
        .where(Product.is_active == True, Product.brand != None)
        .group_by(Product.brand)
    )
    all_brands = [
        {"name": b[0], "slug": persian_slugify(b[0]), "count": b[1]}
        for b in brand_q.all()
        if b[0] and b[0].strip()
    ]

    # Query param helper closures for template
    def set_query_param(key, value):
        url = request.url.replace_query_params(
            **{**dict(request.query_params), key: value}
        )
        return str(url)

    def remove_query_param(key):
        params = dict(request.query_params)
        params.pop(key, None)
        url = request.url.replace_query_params(**params)
        return str(url)

    ctx["products"] = products
    ctx["total_count"] = total_count
    ctx["current_page"] = page
    ctx["total_pages"] = total_pages
    ctx["search_query"] = q or ""
    ctx["active_cat_id"] = category_id
    ctx["active_brand"] = brand or ""
    ctx["current_category"] = current_category
    ctx["current_brand"] = brand or ""
    ctx["in_stock_only"] = in_stock == 1
    ctx["sort_by"] = sort
    ctx["all_brands"] = all_brands
    ctx["request_path"] = request.url.path
    ctx["set_query_param"] = set_query_param
    ctx["remove_query_param"] = remove_query_param

    # Custom SEO Titles
    if q:
        ctx["page_title"] = f"نتایج جستجو برای {q} (تعداد {total_count})"
        ctx["page_meta_desc"] = (
            f"خرید آنلاین بهترین کالاهای مرتبط با {q} در فروشگاه {settings.STORE_NAME}"
        )
    elif current_category:
        ctx["page_title"] = f"خرید محصولات دسته‌بندی {current_category.name}"
        ctx["page_meta_desc"] = (
            f"خرید آنلاین انواع محصولات و ملزومات در دسته {current_category.name} با ضمانت اصالت و ارسال سریع"
        )
    elif brand:
        ctx["page_title"] = f"خرید محصولات برند {brand}"
        ctx["page_meta_desc"] = (
            f"مشاهده و خرید تمامی غذاها و ملزومات حیوانات خانگی برند معتبر {brand} با اصالت ۱۰۰٪ کالا"
        )

    return templates.TemplateResponse(
        request=request, name="store/products.html", context=ctx
    )


@router.get("/product/{product_identifier}", response_class=HTMLResponse)
async def storefront_product_detail(
    request: Request, product_identifier: str, db: AsyncSession = Depends(get_db)
):
    """SEO-Optimized Product Detail Page with Rich Schema & Variations"""
    match = re.match(r"^(\d+)", product_identifier)
    if not match:
        raise HTTPException(status_code=404, detail="محصول مورد نظر یافت نشد")
    product_id = int(match.group(1))
    ctx = await get_common_context(request, db)

    res = await db.execute(
        select(Product)
        .options(selectinload(Product.variations), selectinload(Product.category))
        .where(Product.id == product_id, Product.is_active == True)
    )
    product = res.scalar_one_or_none()
    if not product:
        raise HTTPException(status_code=404, detail="محصول مورد نظر یافت نشد")

    product.slug = persian_slugify(product.title)
    if product.brand:
        product.brand_slug = persian_slugify(product.brand)
    if product.category:
        product.category_slug = persian_slugify(product.category.name)

    # Reviews
    rev_res = await db.execute(
        select(Review)
        .options(selectinload(Review.user))
        .where(Review.product_id == product.id, Review.is_approved == True)
        .order_by(desc(Review.created_at))
    )
    reviews = rev_res.scalars().all()
    avg_rating = (sum(r.rating for r in reviews) / len(reviews)) if reviews else 5.0

    # SEO Metadata & Schemas
    base_url = ctx["base_url"]
    prod_canonical = (
        f"{base_url}/product/{product.id}-{product.slug}"
        if product.slug
        else f"{base_url}/product/{product.id}"
    )

    img_full = product.image_url or f"{base_url}/static/images/default-product.png"
    if img_full and not img_full.startswith("http"):
        img_full = f"{base_url}/{img_full.lstrip('/')}"

    crumbs = [{"name": "خانه", "url": "/"}]
    if product.category:
        crumbs.append(
            {
                "name": product.category.name,
                "url": f"/category/{product.category.id}-{product.category_slug}"
                if product.category_slug
                else f"/category/{product.category.id}",
            }
        )
    crumbs.append({"name": product.title, "url": prod_canonical})

    ctx["product"] = product
    ctx["product_url"] = prod_canonical
    ctx["product_meta_desc"] = clean_description_meta(
        product.description or product.title, 160
    )
    ctx["product_image_full"] = img_full
    ctx["reviews"] = reviews
    ctx["reviews_count"] = len(reviews)
    ctx["avg_rating"] = avg_rating
    ctx["product_schema"] = generate_product_schema(product, base_url, reviews)
    ctx["breadcrumb_schema"] = generate_breadcrumb_schema(crumbs, base_url)

    # Initial price
    if product.is_variable and product.variations:
        active_vars = [v for v in product.variations if v.is_active]
        ctx["initial_price"] = (
            active_vars[0].current_price_irr
            if active_vars
            else product.current_price_irr
        )
    else:
        ctx["initial_price"] = product.current_price_irr

    # Related Products (Same category, excluding this product)
    rel_query = (
        select(Product)
        .options(selectinload(Product.variations), selectinload(Product.category))
        .where(Product.is_active == True, Product.id != product.id)
    )
    if product.category_id:
        rel_query = rel_query.where(Product.category_id == product.category_id)
    rel_res = await db.execute(rel_query.limit(4))
    related_products = rel_res.scalars().all()
    for rp in related_products:
        rp.slug = persian_slugify(rp.title)
        if rp.brand:
            rp.brand_slug = persian_slugify(rp.brand)
    ctx["related_products"] = related_products

    return templates.TemplateResponse(
        request=request, name="store/product_detail.html", context=ctx
    )


@router.get("/category/{category_identifier}", response_class=HTMLResponse)
async def storefront_category_view(
    request: Request, category_identifier: str, db: AsyncSession = Depends(get_db)
):
    """Dedicated category archive page"""
    match = re.match(r"^(\d+)", category_identifier)
    if not match:
        raise HTTPException(status_code=404, detail="دسته‌بندی مورد نظر یافت نشد")
    category_id = int(match.group(1))
    return await storefront_catalog(
        request=request,
        q=request.query_params.get("q"),
        category_id=category_id,
        brand=request.query_params.get("brand"),
        in_stock=1 if request.query_params.get("in_stock") == "1" else None,
        sort=request.query_params.get("sort", "newest"),
        page=int(request.query_params.get("page", 1))
        if request.query_params.get("page", "").isdigit()
        else 1,
        db=db,
    )


@router.get("/brand/{brand_name}", response_class=HTMLResponse)
async def storefront_brand_view(
    request: Request, brand_name: str, db: AsyncSession = Depends(get_db)
):
    """Dedicated brand archive page"""
    cleaned_brand = brand_name.replace("-", " ")
    return await storefront_catalog(
        request=request,
        q=request.query_params.get("q"),
        category_id=None,
        brand=cleaned_brand,
        in_stock=1 if request.query_params.get("in_stock") == "1" else None,
        sort=request.query_params.get("sort", "newest"),
        page=int(request.query_params.get("page", 1))
        if request.query_params.get("page", "").isdigit()
        else 1,
        db=db,
    )


@router.get("/wishlist", response_class=HTMLResponse)
async def storefront_wishlist(request: Request, db: AsyncSession = Depends(get_db)):
    """Dedicated Wishlist / Favorite Products Page"""
    ctx = await get_common_context(request, db)
    ctx["current_route"] = "wishlist"

    customer = ctx.get("current_customer")
    wishlist_products = []
    if customer:
        w_res = await db.execute(
            select(Product)
            .join(WishlistItem, WishlistItem.product_id == Product.id)
            .where(WishlistItem.user_id == customer.id, Product.is_active == True)
            .order_by(desc(WishlistItem.created_at))
        )
        wishlist_products = w_res.scalars().all()

    ctx["wishlist_products"] = wishlist_products
    return templates.TemplateResponse(
        request=request, name="store/wishlist.html", context=ctx
    )


@router.get("/cart", response_class=HTMLResponse)
async def storefront_cart(request: Request, db: AsyncSession = Depends(get_db)):
    """Dedicated Shopping Cart Page"""
    ctx = await get_common_context(request, db)
    ctx["current_route"] = "cart"
    return templates.TemplateResponse(
        request=request, name="store/cart.html", context=ctx
    )


@router.get("/checkout", response_class=HTMLResponse)
async def storefront_checkout(request: Request, db: AsyncSession = Depends(get_db)):
    """Dedicated Order Checkout Page"""
    ctx = await get_common_context(request, db)
    ctx["current_route"] = "checkout"

    # Shipping Methods
    ship_res = await db.execute(
        select(ShippingMethod)
        .where(ShippingMethod.is_active.is_(True))
        .order_by(ShippingMethod.sort_order, ShippingMethod.id)
    )
    ctx["shipping_methods"] = ship_res.scalars().all()

    # Active crypto accounts check
    from app.models.card import BankCard
    from sqlalchemy import func

    crypto_count = (
        await db.scalar(
            select(func.count(BankCard.id)).where(
                BankCard.is_active.is_(True),
                BankCard.gateway_type == "CRYPTO_WALLET",
            )
        )
        or 0
    )
    ctx["has_crypto_gateway"] = crypto_count > 0

    return templates.TemplateResponse(
        request=request, name="store/checkout.html", context=ctx
    )


@router.get("/order/success/{order_number}", response_class=HTMLResponse)
async def storefront_order_success(
    request: Request, order_number: str, db: AsyncSession = Depends(get_db)
):
    """Order Success and Payment Information Screen"""
    client_ip = get_client_ip(request)
    is_allowed, _ = await check_rate_limit(
        f"order_success:{client_ip}", limit=15, period_seconds=60
    )
    if not is_allowed:
        raise HTTPException(
            status_code=429,
            detail="تعداد درخواست‌های مشاهده سفارش بیش از حد مجاز است. لطفاً چند دقیقه دیگر تلاش فرمایید.",
        )

    ctx = await get_common_context(request, db)

    res = await db.execute(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.bank_card))
        .where(Order.order_number == order_number)
    )
    order = res.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="سفارش مورد نظر یافت نشد")

    current_cust = ctx.get("current_customer")
    is_owner = bool(current_cust and order.user_id == current_cust.id)
    guest_order_num = request.cookies.get("last_order_num")
    if guest_order_num == order.order_number:
        is_owner = True

    if not is_owner:
        if order.shipping_full_name:
            parts = order.shipping_full_name.strip().split()
            order.shipping_full_name = (
                f"{parts[0]} {parts[1][0]}."
                if len(parts) > 1
                else (parts[0][:3] + "***")
            )
        if order.shipping_phone and len(order.shipping_phone) >= 8:
            order.shipping_phone = (
                order.shipping_phone[:4] + "***" + order.shipping_phone[-4:]
            )
        if order.shipping_address:
            order.shipping_address = (
                order.shipping_address[:8] + "..."
                if len(order.shipping_address) > 8
                else "***"
            )
        order.customer_notes = None

    ctx["order"] = order
    ctx["status_title"] = (
        OrderStatus(order.status).fa_title
        if order.status in OrderStatus._value2member_map_
        else order.status
    )
    ctx["bank_card"] = order.bank_card

    return templates.TemplateResponse(
        request=request, name="store/order_success.html", context=ctx
    )


@router.get("/order-track", response_class=HTMLResponse)
@router.get("/order-tracking", response_class=HTMLResponse)
async def storefront_order_tracking(
    request: Request,
    q: Optional[str] = Query(None),
    query: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Order and Shipping Tracking Page"""
    ctx = await get_common_context(request, db)
    ctx["current_route"] = "track"
    raw_search = (q or query or "").strip()
    search_val = sanitize_text(raw_search, max_length=64)
    ctx["query"] = search_val
    ctx["searched"] = bool(search_val)

    found_orders = []
    if search_val:
        # Rate limit order queries to prevent brute-forcing/scraping customer data
        client_ip = get_client_ip(request)
        is_allowed, _ = await check_rate_limit(
            f"order_track:{client_ip}", limit=10, period_seconds=60
        )
        if not is_allowed:
            ctx["error"] = (
                "تعداد درخواست‌های استعلام سفارش بیش از حد مجاز است. لطفاً دقایقی بعد مجدداً تلاش فرمایید."
            )
            return templates.TemplateResponse(
                request=request, name="store/order_tracking.html", context=ctx
            )

        # Search by order_number or phone
        q_res = await db.execute(
            select(Order)
            .options(
                selectinload(Order.items).selectinload(OrderItem.product),
                selectinload(Order.items).selectinload(OrderItem.variation),
            )
            .where(
                or_(
                    Order.order_number == search_val, Order.shipping_phone == search_val
                )
            )
            .order_by(desc(Order.id))
            .limit(10)
        )
        orders = q_res.scalars().all()
        for o in orders:
            is_exact_order = search_val == o.order_number
            raw_phone = o.shipping_phone or ""
            if len(raw_phone) >= 8:
                masked_phone = raw_phone[:4] + "***" + raw_phone[-4:]
            else:
                masked_phone = "***"

            if is_exact_order:
                display_name = o.shipping_full_name
                tracking_code = o.tracking_code
                order_items = [
                    {
                        "product_title": it.product.title if it.product else "کالا",
                        "variation_title": it.variation.title if it.variation else None,
                        "quantity": it.quantity,
                        "unit_price_irr": it.unit_price_irr,
                    }
                    for it in o.items
                ]
            else:
                # Mask name and omit item details for phone-number searches
                parts = (o.shipping_full_name or "").strip().split()
                display_name = (
                    f"{parts[0]} {parts[1][0]}."
                    if len(parts) > 1
                    else (parts[0][:3] + "***" if parts else "مشتری")
                )
                tracking_code = (
                    (o.tracking_code[:3] + "****" + o.tracking_code[-2:])
                    if (o.tracking_code and len(o.tracking_code) > 5)
                    else "****"
                )
                order_items = []

            found_orders.append(
                {
                    "id": o.id,
                    "order_number": o.order_number,
                    "customer_name": display_name,
                    "total_amount_irr": o.total_amount_irr if is_exact_order else None,
                    "status": o.status,
                    "status_title": OrderStatus(o.status).fa_title
                    if o.status in OrderStatus._value2member_map_
                    else o.status,
                    "tracking_code": tracking_code,
                    "courier_name": o.courier_name,
                    "courier_phone": o.courier_phone,
                    "masked_phone": masked_phone,
                    "created_at_fa": o.created_at.strftime("%Y/%m/%d - %H:%M")
                    if o.created_at
                    else "-",
                    "order_items": order_items,
                    "is_exact_order": is_exact_order,
                }
            )

    else:
        current_cust = ctx.get("current_customer")
        if current_cust:
            q_res = await db.execute(
                select(Order)
                .options(
                    selectinload(Order.items).selectinload(OrderItem.product),
                    selectinload(Order.items).selectinload(OrderItem.variation),
                )
                .where(Order.user_id == current_cust.id)
                .order_by(desc(Order.id))
                .limit(10)
            )
            orders = q_res.scalars().all()
            for o in orders:
                found_orders.append(
                    {
                        "id": o.id,
                        "order_number": o.order_number,
                        "customer_name": o.shipping_full_name or "شما",
                        "total_amount_irr": o.total_amount_irr,
                        "status": o.status,
                        "status_title": OrderStatus(o.status).fa_title
                        if o.status in OrderStatus._value2member_map_
                        else o.status,
                        "tracking_code": o.tracking_code,
                        "courier_name": o.courier_name,
                        "courier_phone": o.courier_phone,
                        "masked_phone": o.shipping_phone or "",
                        "created_at_fa": o.created_at.strftime("%Y/%m/%d - %H:%M")
                        if o.created_at
                        else "-",
                        "order_items": [
                            {
                                "product_title": it.product.title
                                if it.product
                                else "کالا",
                                "variation_title": it.variation.title
                                if it.variation
                                else None,
                                "quantity": it.quantity,
                                "unit_price_irr": it.unit_price_irr,
                            }
                            for it in o.items
                        ],
                    }
                )
            if found_orders:
                ctx["is_customer_recent"] = True

    ctx["orders"] = found_orders
    return templates.TemplateResponse(
        request=request, name="store/order_tracking.html", context=ctx
    )


# ==========================================
# 2. Storefront Client API Endpoints
# ==========================================


@router.post("/api/store/order")
async def store_create_order(
    request: Request, payload: StoreOrderRequest, db: AsyncSession = Depends(get_db)
):
    """Create order from web storefront, deduct stock, assign card, and send alerts"""
    # 0. Anti-abuse rate limiting (Max 10 checkouts per minute per IP)
    client_ip = get_client_ip(request)
    is_allowed, _ = await check_rate_limit(
        f"checkout:{client_ip}", limit=10, period_seconds=60
    )
    if not is_allowed:
        raise HTTPException(
            status_code=429,
            detail="تعداد تلاش‌های ثبت سفارش بیش از حد مجاز است. لطفاً چند دقیقه دیگر مجدداً اقدام فرمایید.",
        )

    if not payload.items:
        raise HTTPException(status_code=400, detail="سبد خرید خالی است")

    # Validate item quantities (strictly between 1 and 100)
    for it in payload.items:
        if not isinstance(it.quantity, int) or it.quantity < 1 or it.quantity > 100:
            raise HTTPException(
                status_code=400,
                detail="تعداد سفارش هر کالا باید عددی بین ۱ تا ۱۰۰ باشد.",
            )

    # 1. Validate stock availability
    cart_tuples = [
        (it.product_id, it.quantity, it.variation_id) for it in payload.items
    ]
    is_valid, err_msg = await check_cart_stock(db, cart_tuples)
    if not is_valid:
        raise HTTPException(status_code=400, detail=err_msg)

    # 2. Strict Iranian phone number validation
    clean_phone = validate_iranian_phone(payload.phone)
    if not clean_phone:
        raise HTTPException(
            status_code=400,
            detail="شماره موبایل وارد شده نامعتبر است. لطفاً یک شماره همراه معتبر ۱۱ رقمی (مانند ۰۹۱۲۳۴۵۶۷۸۹) وارد نمایید.",
        )

    # Input sanitization against Stored XSS
    customer_name = sanitize_text(payload.customer_name, max_length=128)
    if not customer_name:
        raise HTTPException(
            status_code=400, detail="لطفاً نام و نام خانوادگی را وارد نمایید."
        )
    address = sanitize_text(payload.address, max_length=500)
    if not address:
        raise HTTPException(
            status_code=400, detail="لطفاً نشانی کامل پستی را وارد نمایید."
        )
    postal_code = (
        sanitize_text(payload.postal_code, max_length=16)
        if payload.postal_code
        else None
    )
    customer_notes = (
        sanitize_text(payload.customer_notes, max_length=500)
        if payload.customer_notes
        else None
    )

    # 3. Find or create user
    user = None
    from app.web.routes.customer_auth import (
        CUSTOMER_COOKIE_NAME,
        verify_customer_session_token,
    )

    c_cookie = request.cookies.get(CUSTOMER_COOKIE_NAME)
    if c_cookie:
        c_uid = verify_customer_session_token(c_cookie)
        if c_uid:
            user = await db.get(User, c_uid)

    if not user:
        # Generate guest user to prevent unauthenticated account takeover/linking by phone number
        seed = f"web_{clean_phone}_{uuid.uuid4().hex}"
        assigned_tg_id = -int(hashlib.md5(seed.encode()).hexdigest()[:12], 16)
        user = User(
            telegram_id=assigned_tg_id,
            full_name=customer_name,
            phone_number=clean_phone,
            address=address,
            postal_code=postal_code,
            preferred_currency="IRT",
            customer_type=CustomerType.RETAIL.value,
            user_source="STOREFRONT_GUEST",
        )
        db.add(user)
        await db.flush()
    else:
        # Update details for verified authenticated customer
        if customer_name and not user.full_name:
            user.full_name = customer_name
        if clean_phone and not user.phone_number:
            user.phone_number = clean_phone
        if address and not user.address:
            user.address = address
        if postal_code and not user.postal_code:
            user.postal_code = postal_code

    # Link referral if provided and user doesn't already have a referrer
    if payload.referrer_code and not user.referrer_id:
        ref_code_clean = payload.referrer_code.strip()
        ref_res = await db.execute(
            select(User).where(
                or_(
                    User.referral_code == ref_code_clean,
                    User.telegram_id
                    == (int(ref_code_clean) if ref_code_clean.isdigit() else -1),
                )
            )
        )
        referrer_obj = ref_res.scalar_one_or_none()
        if referrer_obj and referrer_obj.id != user.id:
            user.referrer_id = referrer_obj.id

    # 3. Calculate item totals and create order items
    items_total = 0
    order_items = []

    is_user_wholesale = user.is_wholesale
    is_user_visitor = user.is_visitor

    for item in payload.items:
        prod = await db.get(Product, item.product_id)
        if not prod or not prod.is_active:
            raise HTTPException(
                status_code=400,
                detail=f"محصول با شناسه {item.product_id} در دسترس نیست",
            )
        if prod.is_sale_upcoming:
            raise HTTPException(
                status_code=400,
                detail=f"فروش محصول «{prod.title}» هنوز آغاز نشده است و امکان ثبت سفارش آن وجود ندارد.",
            )
        if getattr(prod, "is_catalog", False):
            raise HTTPException(
                status_code=400,
                detail=f"محصول «{prod.title}» در حالت کاتالوگ است و باید از طریق استعلام سفارش داده شود.",
            )

        var = None
        if item.variation_id:
            var = await db.get(ProductVariation, item.variation_id)
            if not var or var.product_id != prod.id or not var.is_active:
                raise HTTPException(
                    status_code=400, detail="تنوع محصول انتخاب شده معتبر نیست"
                )
            unit_price = var.get_effective_price(
                is_wholesale=is_user_wholesale,
                is_visitor=is_user_visitor,
                quantity=item.quantity,
            )
        else:
            unit_price = prod.get_effective_price(
                is_wholesale=is_user_wholesale,
                is_visitor=is_user_visitor,
                quantity=item.quantity,
            )

        item_total = unit_price * item.quantity
        items_total += item_total

        order_items.append(
            OrderItem(
                product_id=prod.id,
                variation_id=var.id if var else None,
                product_title=prod.title,
                variation_title=var.title if var else None,
                quantity=item.quantity,
                unit_price_irr=unit_price,
                total_price_irr=item_total,
            )
        )

    # 4. Shipping method & calculation
    shipping_cost = 0
    shipping_title = "ارسال پستی"
    if payload.shipping_method_id:
        ship_method = await db.get(ShippingMethod, payload.shipping_method_id)
        if ship_method and ship_method.is_active:
            shipping_cost = ship_method.cost_irr or 0
            shipping_title = ship_method.title

    # 5. Coupon validation & discount
    discount_amount = 0
    coupon_id = None
    if payload.coupon_code and payload.coupon_code.strip():
        c_code = payload.coupon_code.strip().upper()
        c_res = await db.execute(
            select(Coupon).where(Coupon.code == c_code, Coupon.is_active == True)
        )
        coupon = c_res.scalar_one_or_none()
        if coupon:
            c_valid, _ = coupon.is_valid(items_total)
            if c_valid:
                discount_amount = coupon.calculate_discount(items_total)
                coupon.used_count = (coupon.used_count or 0) + 1
                coupon_id = coupon.id

    final_total = max(0, items_total + shipping_cost - discount_amount)

    # 6. Assign Payment Account (Round-Robin based on gateway_type)
    gw_type = payload.gateway_type or "IRANIAN_CARD"
    assigned_card = None
    if gw_type in ["CRYPTO_WALLET", "CRYPTO_AUTOMATED"]:
        assigned_card = await get_next_payment_account(db, gateway_type="CRYPTO_WALLET")
    if not assigned_card:
        assigned_card = await get_next_bank_card(db)

    assigned_card_id = assigned_card.id if assigned_card else None

    # Allocate unique payment delta for Bank SMS matching
    delta = 0
    if gw_type == "IRANIAN_CARD" and getattr(
        settings, "BANK_SMS_AUTO_VERIFY_ENABLED", True
    ):
        from app.services.unique_amount import allocate_unique_payment_delta

        delta = await allocate_unique_payment_delta(db, final_total, assigned_card_id)

    final_total_with_delta = final_total + delta

    # 7. Create Order Record
    order_num = f"ORD-{datetime.now(timezone.utc).replace(tzinfo=None).strftime('%y%m%d')}-{uuid.uuid4().hex[:4].upper()}"
    deliv_type = infer_delivery_type_from_title(shipping_title)
    clean_loc_url = sanitize_text(payload.location_url, max_length=500) if payload.location_url else None
    if not clean_loc_url and payload.latitude is not None and payload.longitude is not None:
        clean_loc_url = f"https://www.google.com/maps?q={payload.latitude},{payload.longitude}"

    order = Order(
        order_number=order_num,
        user_id=user.id,
        bank_card_id=assigned_card_id,
        items_total_irr=items_total,
        shipping_cost_irr=shipping_cost,
        shipping_method_id=payload.shipping_method_id,
        shipping_method_title=shipping_title,
        delivery_type=deliv_type,
        shipping_latitude=payload.latitude,
        shipping_longitude=payload.longitude,
        shipping_location_url=clean_loc_url,
        discount_amount_irr=discount_amount,
        coupon_id=coupon_id,
        coupon_code=payload.coupon_code.strip().upper() if coupon_id else None,
        total_amount_irr=final_total_with_delta,
        payment_delta_irr=delta,
        payment_gateway_type=gw_type,
        payment_account_identifier=assigned_card.card_number if assigned_card else None,
        status=OrderStatus.PENDING_PAYMENT.value,
        is_inventory_deducted=True,
        shipping_full_name=customer_name,
        shipping_phone=clean_phone,
        shipping_address=address,
        shipping_postal_code=postal_code,
        customer_notes=customer_notes,
    )
    db.add(order)
    await db.flush()

    # Link items to order and deduct stock
    for oi in order_items:
        oi.order_id = order.id
        db.add(oi)

        # Inventory deduction
        if oi.variation_id:
            v_obj = await db.get(ProductVariation, oi.variation_id)
            if v_obj:
                v_obj.stock_quantity = max(0, (v_obj.stock_quantity or 0) - oi.quantity)
        else:
            p_obj = await db.get(Product, oi.product_id)
            if p_obj:
                p_obj.stock_quantity = max(0, (p_obj.stock_quantity or 0) - oi.quantity)

    await db.commit()

    # If automated crypto gateway is enabled and chosen, generate payment link
    crypto_pay_url = None
    if (
        gw_type in ["CRYPTO_WALLET", "CRYPTO_AUTOMATED"]
        and CryptoGatewayService.is_automated_gateway_enabled()
    ):
        calc_amount = round(final_total / 95000.0, 2)
        inv = await CryptoGatewayService.create_invoice(
            order_number=order.order_number,
            amount=calc_amount,
            currency="USD",
            description=f"Store Order {order.order_number}",
            callback_url=f"{settings.clean_webapp_url}/api/crypto/webhook/{settings.CRYPTO_GATEWAY_PROVIDER.lower()}",
            return_url=f"{settings.clean_webapp_url}/api/crypto/callback/success",
        )
        if inv.get("success"):
            crypto_pay_url = inv.get("pay_url")

    # Send notifications to Telegram Supergroup
    try:
        await send_new_order_alert(bot, db, order.id)
    except Exception as e:
        logger.warning(
            f"Could not dispatch Telegram alert for web order {order.id}: {e}"
        )

    resp_data = {
        "success": True,
        "order_number": order.order_number,
        "order_id": order.id,
        "total_amount_irr": order.total_amount_irr,
        "payment_gateway_type": order.payment_gateway_type,
        "card_number": assigned_card.card_number if assigned_card else None,
        "cardholder_name": assigned_card.cardholder_name if assigned_card else None,
        "bank_name": assigned_card.bank_name if assigned_card else None,
        "iban": assigned_card.iban if assigned_card else None,
        "instructions": assigned_card.instructions if assigned_card else None,
        "crypto_pay_url": crypto_pay_url,
    }
    resp = JSONResponse(content=resp_data)
    resp.set_cookie(
        "last_order_num",
        order.order_number,
        max_age=86400,
        httponly=True,
        samesite="lax",
    )
    return resp


@router.post("/api/store/upload-receipt")
async def store_upload_receipt(
    request: Request,
    order_id: int = Form(...),
    order_number: Optional[str] = Form(None),
    receipt_image: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    """Upload payment card-to-card receipt with strict file security & anti-abuse checks"""
    # 0. Anti-abuse rate limit (Max 5 receipt uploads per minute per IP)
    client_ip = get_client_ip(request)
    is_allowed, _ = await check_rate_limit(
        f"receipt_upload:{client_ip}", limit=5, period_seconds=60
    )
    if not is_allowed:
        raise HTTPException(
            status_code=429,
            detail="تعداد تلاش‌های ارسال فیش بیش از حد مجاز است. لطفاً چند دقیقه دیگر مجدداً تلاش فرمایید.",
        )

    order = await db.get(Order, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="سفارش یافت نشد")

    # Verify order ownership: order_number is strictly required
    if not order_number or order_number.strip() != order.order_number:
        raise HTTPException(status_code=403, detail="شماره سفارش نامعتبر است.")

    # SEC-06: Only allow uploading receipt if order is in valid pending state
    if order.status not in [
        OrderStatus.PENDING_PAYMENT.value,
        OrderStatus.PENDING_APPROVAL.value,
    ]:
        raise HTTPException(
            status_code=400,
            detail="امکان ارسال یا تغییر فیش برای این سفارش وجود ندارد (وضعیت سفارش نامعتبر است).",
        )

    # SEC-05: Enforce strict file size limits (Max 10 MB)
    MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB
    content = await receipt_image.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail="حجم تصویر فیش بیش از حد مجاز است (حداکثر حجم مجاز ۱۰ مگابایت می‌باشد).",
        )

    # SEC-05: Magic bytes verification (JPEG, PNG, WEBP)
    if not is_valid_image(content):
        raise HTTPException(
            status_code=400,
            detail="فایل ارسالی تصویر معتبر نمی‌باشد (فرمت‌های مجاز: JPEG, PNG, WEBP).",
        )

    # SEC-05: Whitelist extensions and generate cryptographically unguessable token
    ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
    raw_ext = Path(receipt_image.filename or "").suffix.lower()
    ext = raw_ext if raw_ext in ALLOWED_EXTENSIONS else ".jpg"
    safe_token = secrets.token_hex(16)
    filename = f"rcpt_web_{order.order_number}_{safe_token}{ext}"
    dest_path = settings.UPLOAD_DIR / "receipts" / filename

    async with aiofiles.open(dest_path, "wb") as f:
        await f.write(content)

    order.receipt_image_url = f"/uploads/receipts/{filename}"
    order.status = OrderStatus.PENDING_APPROVAL.value
    await db.commit()

    # Send receipt to Supergroup topic for approval
    try:
        await send_receipt_for_approval(bot, db, order.id)
    except Exception as e:
        logger.warning(
            f"Could not send receipt approval alert for order {order.id}: {e}"
        )

    return {"success": True, "message": "رسید با موفقیت ثبت شد و در صف بررسی قرار گرفت"}


class SubmitTxidRequest(BaseModel):
    order_id: int
    txid: str
    order_number: str


@router.post("/api/store/submit-txid")
async def store_submit_txid(
    payload: SubmitTxidRequest, db: AsyncSession = Depends(get_db)
):
    """Submit blockchain transaction hash (TXID) for crypto order"""
    order = await db.get(Order, payload.order_id)
    if not order:
        raise HTTPException(status_code=404, detail="سفارش یافت نشد")

    # Verify order ownership: order_number is strictly required
    if not payload.order_number or payload.order_number.strip() != order.order_number:
        raise HTTPException(status_code=403, detail="شماره سفارش نامعتبر است.")

    if order.status not in [
        OrderStatus.PENDING_PAYMENT.value,
        OrderStatus.PENDING_APPROVAL.value,
    ]:
        raise HTTPException(
            status_code=400, detail="امکان ثبت هش برای این سفارش وجود ندارد"
        )

    clean_txid = sanitize_text(payload.txid.strip())
    if len(clean_txid) < 8:
        raise HTTPException(status_code=400, detail="هش تراکنش نامعتبر است")

    order.crypto_txid = clean_txid
    order.status = OrderStatus.PENDING_APPROVAL.value
    await db.commit()

    try:
        await send_receipt_for_approval(bot, db, order.id)
    except Exception as e:
        logger.warning(
            f"Could not send receipt approval alert for order {order.id}: {e}"
        )

    return {
        "success": True,
        "message": "هش تراکنش با موفقیت ثبت و در صف بررسی قرار گرفت",
    }


@router.post("/api/store/validate-coupon")
async def store_validate_coupon(
    request: Request, payload: ValidateCouponRequest, db: AsyncSession = Depends(get_db)
):
    """Validate discount coupon code with anti-bruteforce protection"""
    # Rate limit coupon checks (Max 20 attempts per minute per IP)
    client_ip = get_client_ip(request)
    is_allowed, _ = await check_rate_limit(
        f"coupon_val:{client_ip}", limit=20, period_seconds=60
    )
    if not is_allowed:
        raise HTTPException(
            status_code=429,
            detail="تعداد استعلام‌های کد تخفیف بیش از حد مجاز است. لطفاً کمی بعد مجدداً امتحان کنید.",
        )

    if not payload.code or not payload.code.strip():
        raise HTTPException(status_code=400, detail="کد تخفیف را وارد فرمایید")

    clean_code = sanitize_text(payload.code, max_length=32).upper()
    c_res = await db.execute(
        select(Coupon).where(Coupon.code == clean_code, Coupon.is_active == True)
    )
    coupon = c_res.scalar_one_or_none()
    if not coupon:
        raise HTTPException(status_code=400, detail="کد تخفیف نامعتبر یا منقضی شده است")

    subtotal = payload.cart_subtotal
    is_c_valid, c_err = coupon.is_valid(subtotal)
    if not is_c_valid:
        raise HTTPException(
            status_code=400, detail=c_err or "کد تخفیف نامعتبر یا منقضی شده است"
        )

    discount = coupon.calculate_discount(subtotal)
    return {"valid": True, "discount_amount": discount}


@router.post("/api/store/review")
async def store_submit_review(
    request: Request, payload: StoreReviewRequest, db: AsyncSession = Depends(get_db)
):
    """Submit customer review from web storefront with moderation queue and XSS protection"""
    # Rate limit reviews (Max 5 reviews per 5 minutes per IP)
    client_ip = get_client_ip(request)
    is_allowed, _ = await check_rate_limit(
        f"review_submit:{client_ip}", limit=5, period_seconds=300
    )
    if not is_allowed:
        raise HTTPException(
            status_code=429,
            detail="تعداد ثبت دیدگاه بیش از حد مجاز است. لطفاً دقایقی دیگر مجدداً امتحان فرمایید.",
        )

    prod = await db.get(Product, payload.product_id)
    if not prod or not prod.is_active:
        raise HTTPException(status_code=404, detail="محصول یافت نشد")

    if not isinstance(payload.rating, int) or payload.rating < 1 or payload.rating > 5:
        raise HTTPException(status_code=400, detail="امتیاز باید عددی بین ۱ تا ۵ باشد")

    # Anti-XSS Sanitization
    author = sanitize_text(payload.author_name, max_length=64) or "کاربر سایت"
    comment = sanitize_text(payload.comment, max_length=1000)
    if not comment:
        raise HTTPException(status_code=400, detail="متن دیدگاه نمی‌تواند خالی باشد")

    # Find or create anonymous/guest web user
    dummy_tg = -abs(int(hashlib.md5(author.encode()).hexdigest()[:8], 16))
    u_res = await db.execute(select(User).where(User.telegram_id == dummy_tg))
    user = u_res.scalar_one_or_none()
    if not user:
        user = User(
            telegram_id=dummy_tg,
            full_name=author,
            customer_type=CustomerType.RETAIL.value,
        )
        db.add(user)
        await db.flush()

    # Security best-practice: guest web reviews default to is_approved=False for admin moderation
    review = Review(
        user_id=user.id,
        product_id=prod.id,
        rating=payload.rating,
        comment=comment,
        is_approved=False,
    )
    db.add(review)
    await db.commit()

    return {
        "success": True,
        "message": "دیدگاه ارزشمند شما با موفقیت ثبت شد و پس از بررسی و تایید مدیریت در سایت نمایش داده خواهد شد.",
    }


# ==========================================
# Wishlist API Endpoints
# ==========================================


class WishlistToggleRequest(BaseModel):
    product_id: int


@router.post("/api/wishlist/toggle")
async def api_wishlist_toggle(
    payload: WishlistToggleRequest, request: Request, db: AsyncSession = Depends(get_db)
):
    """Toggle a product in customer's wishlist"""
    from app.web.routes.customer_auth import (
        CUSTOMER_COOKIE_NAME,
        verify_customer_session_token,
    )

    customer_id = None
    c_cookie = request.cookies.get(CUSTOMER_COOKIE_NAME)
    if c_cookie:
        customer_id = verify_customer_session_token(c_cookie)

    if not customer_id:
        return {"success": True, "in_wishlist": None, "is_guest": True}

    prod = await db.get(Product, payload.product_id)
    if not prod:
        raise HTTPException(status_code=404, detail="محصول یافت نشد")

    res = await db.execute(
        select(WishlistItem).where(
            WishlistItem.user_id == customer_id,
            WishlistItem.product_id == payload.product_id,
        )
    )
    existing = res.scalar_one_or_none()
    if existing:
        await db.delete(existing)
        await db.commit()
        in_wishlist = False
    else:
        new_item = WishlistItem(user_id=customer_id, product_id=payload.product_id)
        db.add(new_item)
        await db.commit()
        in_wishlist = True

    count_res = await db.execute(
        select(func.count(WishlistItem.id)).where(WishlistItem.user_id == customer_id)
    )
    count = count_res.scalar() or 0

    return {"success": True, "in_wishlist": in_wishlist, "count": count}


@router.get("/api/wishlist")
async def api_get_wishlist(request: Request, db: AsyncSession = Depends(get_db)):
    """Fetch wishlist product IDs for the logged-in customer"""
    from app.web.routes.customer_auth import (
        CUSTOMER_COOKIE_NAME,
        verify_customer_session_token,
    )

    customer_id = None
    c_cookie = request.cookies.get(CUSTOMER_COOKIE_NAME)
    if c_cookie:
        customer_id = verify_customer_session_token(c_cookie)

    if not customer_id:
        return {"wishlist_ids": []}

    res = await db.execute(
        select(WishlistItem.product_id).where(WishlistItem.user_id == customer_id)
    )
    ids = [r[0] for r in res.all()]
    return {"wishlist_ids": ids}


@router.get("/api/wishlist/products")
async def api_get_wishlist_products(
    ids: str = Query(..., description="Comma-separated product IDs"),
    db: AsyncSession = Depends(get_db),
):
    """Return product objects for given IDs (for guest wishlist hydration)"""
    try:
        pids = [int(x.strip()) for x in ids.split(",") if x.strip().isdigit()][:50]
    except Exception:
        pids = []

    if not pids:
        return {"products": []}

    res = await db.execute(
        select(Product).where(Product.id.in_(pids), Product.is_active == True)
    )
    products = res.scalars().all()
    out = []
    for p in products:
        out.append(
            {
                "id": p.id,
                "title": p.title,
                "price": p.min_price_irr or p.current_price_irr or 0,
                "image_url": p.image_url,
                "brand": p.brand,
                "stock": p.stock_quantity or 0,
                "is_catalog": getattr(p, "is_catalog", False),
            }
        )
    return {"products": out}


# ==========================================
# 3. SEO Files: sitemap.xml & robots.txt
# ==========================================


@router.get("/sitemap.xml", response_class=Response)
async def storefront_sitemap(request: Request, db: AsyncSession = Depends(get_db)):
    """Dynamic XML Sitemap adhering to Google Search Console specs"""
    base_url = get_storefront_base_url(request)

    prod_res = await db.execute(select(Product).where(Product.is_active == True))
    products = prod_res.scalars().all()

    cat_res = await db.execute(select(Category).where(Category.is_active == True))
    categories = cat_res.scalars().all()

    brand_res = await db.execute(
        select(Product.brand)
        .where(Product.is_active == True, Product.brand != None)
        .distinct()
    )
    brands = [b[0] for b in brand_res.all() if b[0] and b[0].strip()]

    xml_content = generate_sitemap_xml(products, categories, brands, base_url)
    return Response(content=xml_content, media_type="application/xml")


@router.get("/robots.txt", response_class=Response)
async def storefront_robots(request: Request):
    """Robots.txt directing search engine crawlers to sitemap and protecting admin/private paths"""
    base_url = get_storefront_base_url(request)
    robots_text = f"""User-agent: *
Allow: /
Allow: /products
Allow: /product/
Allow: /category/
Allow: /brand/
Allow: /order-track
Allow: /static/
Allow: /uploads/products/

Disallow: /admin/
Disallow: /api/
Disallow: /uploads/receipts/

Sitemap: {base_url}/sitemap.xml
"""
    return Response(content=robots_text, media_type="text/plain")
