import os
import uuid
import hashlib
import logging
from pathlib import Path
from typing import List, Optional
import aiofiles
from fastapi import (
    APIRouter,
    Depends,
    Request,
    Form,
    File,
    UploadFile,
    HTTPException,
    status,
)
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sqlalchemy import desc, update, case
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
import jdatetime

from app.config import settings
from app.database import get_db
from app.web.auth import get_current_webapp_user
from app.utils.security import is_valid_image, sanitize_text
from app.models.product import Category, Product, ProductVariation
from app.models.shipping import ShippingMethod
from app.models.card import BankCard
from app.models.user import User, CustomerType
from app.models.wishlist import WishlistItem
from app.models.order import (
    Order,
    OrderItem,
    OrderStatus,
    infer_delivery_type_from_title,
)
from app.models.coupon import Coupon
from app.models.wallet import WalletTransaction, WalletTransactionType
from app.services.currency import get_pricing_config, get_eur_rate
from app.services.round_robin import get_next_payment_account
from app.services.inventory import check_cart_stock
from app.services.reporting import send_new_order_alert, send_receipt_for_approval
from app.services.gamification import get_loyalty_config
from app.bot.bot_instance import bot

logger = logging.getLogger("store_bot.webapp")
router = APIRouter()

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


class WebAppCartItem(BaseModel):
    product_id: int
    variation_id: Optional[int] = None
    quantity: int = Field(..., ge=1, le=100)
    scheduled_day: Optional[str] = None  # e.g. "saturday", "sunday", ...
    scheduled_date: Optional[str] = None  # e.g. "2026-11-07"


class WebAppOrderCreateRequest(BaseModel):
    telegram_id: Optional[int] = None
    username: Optional[str] = None
    customer_name: str
    phone: str
    address: str
    postal_code: Optional[str] = None
    shipping_method_id: Optional[int] = None
    currency: Optional[str] = "OMR"
    gateway_type: Optional[str] = "COD"  # COD, BANK_TRANSFER, WALLET, CARD, CRYPTO
    use_wallet: Optional[bool] = False
    coupon_code: Optional[str] = None
    referrer_code: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    location_url: Optional[str] = None
    delivery_shift: Optional[str] = "DAILY_LUNCH_12_15"
    items: List[WebAppCartItem]


class WebAppProfileUpdateRequest(BaseModel):
    telegram_id: int
    full_name: Optional[str] = None
    phone_number: Optional[str] = None
    address: Optional[str] = None
    postal_code: Optional[str] = None
    preferred_currency: Optional[str] = "IRT"
    username: Optional[str] = None


@router.get("/webapp", response_class=HTMLResponse)
async def webapp_page(request: Request):
    """Serve the Telegram Mini App SPA"""
    bot_user = "StoreBot"
    try:
        me = await bot.get_me()
        if me and me.username:
            bot_user = me.username
    except Exception:
        pass

    response = templates.TemplateResponse(
        request=request,
        name="webapp.html",
        context={
            "request": request,
            "bot_username": bot_user,
            "store_name": settings.STORE_NAME,
            "store_brand_icon": settings.STORE_BRAND_ICON,
            "store_slogan": settings.STORE_SLOGAN,
        },
    )
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


@router.get("/api/webapp/bootstrap")
async def webapp_bootstrap(
    telegram_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    tg_user: Optional[dict] = Depends(get_current_webapp_user),
):
    """Fetch initial data for Telegram Mini App: categories, products, brands, tags, shipping methods, user wallet & role"""
    clean_tg_id = None
    if isinstance(tg_user, dict) and "id" in tg_user:
        clean_tg_id = int(tg_user["id"])
    elif telegram_id:
        try:
            clean_tg_id = int(str(telegram_id).strip())
        except (ValueError, TypeError):
            clean_tg_id = None

    cached_global = await cache_get("webapp_bootstrap_global")
    if cached_global and isinstance(cached_global, dict):
        categories = cached_global.get("categories", [])
        products = cached_global.get("products", [])
        brands_set = set(cached_global.get("brands", []))
        tags_set = set(cached_global.get("tags", []))
        shipping_methods = cached_global.get("shipping_methods", [])
        usd_rate = cached_global.get("usd_rate", float(settings.DEFAULT_USD_RATE))
        margin_percent = cached_global.get(
            "margin_percent", float(settings.DEFAULT_MARGIN_PERCENT)
        )
        fixed_fee = cached_global.get("fixed_fee", float(settings.DEFAULT_FIXED_FEE))
        eur_rate = cached_global.get("eur_rate", round(usd_rate * 1.08))
        active_gateways = cached_global.get("active_gateways", ["BANK_TRANSFER"])
        payment_methods = cached_global.get("payment_methods", [])
    else:
        # 0. Currency rates
        try:
            usd_rate, margin_percent, fixed_fee = await get_pricing_config(db)
            eur_rate = await get_eur_rate(db)
        except Exception as e:
            logger.error(f"Error reading pricing config: {e}")
            usd_rate = float(settings.DEFAULT_USD_RATE)
            margin_percent = float(settings.DEFAULT_MARGIN_PERCENT)
            fixed_fee = float(settings.DEFAULT_FIXED_FEE)
            eur_rate = round(usd_rate * 1.08)

        # 1. Categories
        cat_res = await db.execute(
            select(Category)
            .where(Category.is_active.is_(True))
            .order_by(Category.id.asc())
        )
        categories = [
            {
                "id": c.id,
                "name": c.name or "دسته‌بندی",
                "description": c.description or "",
            }
            for c in cat_res.scalars().all()
        ]

        # 2. Products with Variations
        products = []
        brands_set = set()
        tags_set = set()

        try:
            from app.models.product import Brand

            brand_res = await db.execute(select(Brand).where(Brand.is_active.is_(True)))
            for b in brand_res.scalars().all():
                if b.name:
                    brands_set.add(b.name.strip())
        except Exception:
            pass

        try:
            prod_res = await db.execute(
                select(Product)
                .options(selectinload(Product.variations))
                .where(Product.is_active.is_(True))
                .order_by(
                    case(
                        (
                            (Product.image_url.isnot(None)) & (Product.image_url != ""),
                            0,
                        ),
                        else_=1,
                    ),
                    Product.id.desc(),
                )
            )
            raw_products = prod_res.scalars().all()

            for p in raw_products:
                try:
                    p_brand = (p.brand or "").strip()
                    if p_brand:
                        brands_set.add(p_brand)

                    p_tags = (p.tags or "").strip()
                    if p_tags:
                        for t in p_tags.split(","):
                            clean_t = t.strip().lstrip("#")
                            if clean_t:
                                tags_set.add(clean_t)

                    img_url = p.image_url
                    if img_url and not img_url.startswith("http"):
                        filename = Path(img_url).name
                        img_url = f"/uploads/products/{filename}"

                    variations_data = []
                    if p.is_variable and getattr(p, "variations", None):
                        for v in p.variations:
                            if not getattr(v, "is_active", True):
                                continue
                            v_irr = v.current_price_irr or 0
                            v_usd = v.base_price_usd or (
                                round(v_irr / usd_rate, 2)
                                if (v_irr and usd_rate > 0)
                                else 0.0
                            )
                            variations_data.append(
                                {
                                    "id": v.id,
                                    "title": v.title or "متغیر",
                                    "base_price_usd": v.base_price_usd or v_usd,
                                    "current_price_irr": v_irr,
                                    "price_usd": v_usd,
                                    "price_irr": v_irr,
                                    "wholesale_price_usd": v.wholesale_price_usd,
                                    "wholesale_price_irr": v.wholesale_price_irr or 0,
                                    "min_wholesale_quantity": v.min_wholesale_quantity
                                    or 1,
                                    "stock_quantity": v.stock_quantity or 0,
                                    "is_active": True,
                                }
                            )

                    min_p = (
                        p.min_price_irr
                        if p.min_price_irr is not None
                        else (p.current_price_irr or 0)
                    )
                    max_p = (
                        p.max_price_irr
                        if p.max_price_irr is not None
                        else (p.current_price_irr or 0)
                    )
                    tot_s = (
                        p.total_stock
                        if p.total_stock is not None
                        else (p.stock_quantity or 0)
                    )

                    price_irr = p.current_price_irr or min_p or 0
                    calc_usd = p.base_price_usd or (
                        round(price_irr / usd_rate, 2)
                        if (price_irr and usd_rate > 0)
                        else 0.0
                    )

                    products.append(
                        {
                            "id": p.id,
                            "title": p.title or "محصول",
                            "brand": p_brand,
                            "tags": p_tags,
                            "category_id": p.category_id,
                            "product_type": getattr(p, "product_type", "simple")
                            or "simple",
                            "is_variable": bool(getattr(p, "is_variable", False)),
                            "is_catalog": bool(getattr(p, "is_catalog", False)),
                            "available_days": getattr(p, "available_days", None),
                            "days_list": getattr(p, "days_list", ["all"]),
                            "title_ar": getattr(p, "title_ar", None),
                            "title_en": getattr(p, "title_en", None),
                            "description_ar": getattr(p, "description_ar", None),
                            "description_en": getattr(p, "description_en", None),
                            "min_price_irr": min_p,
                            "max_price_irr": max_p,
                            "total_stock": tot_s,
                            "variations": variations_data,
                            "base_price_usd": p.base_price_usd or calc_usd,
                            "current_price_irr": price_irr,
                            "compare_at_price_irr": getattr(
                                p, "compare_at_price_irr", None
                            ),
                            "special_sale_until": p.special_sale_until.isoformat()
                            if getattr(p, "special_sale_until", None)
                            else None,
                            "sale_starts_at": p.sale_starts_at.isoformat()
                            if getattr(p, "sale_starts_at", None)
                            else None,
                            "has_discount": getattr(p, "has_discount", False),
                            "discount_percent": getattr(p, "discount_percent", 0),
                            "is_special_sale_active": getattr(
                                p, "is_special_sale_active", False
                            ),
                            "is_sale_upcoming": getattr(p, "is_sale_upcoming", False),
                            "price_usd": calc_usd,
                            "price_irr": price_irr,
                            "wholesale_price_usd": p.wholesale_price_usd,
                            "wholesale_price_irr": p.wholesale_price_irr or 0,
                            "min_wholesale_quantity": p.min_wholesale_quantity or 1,
                            "stock_quantity": p.stock_quantity or 0,
                            "description": p.description or "",
                            "image_url": img_url,
                        }
                    )
                except Exception as pe:
                    logger.error(f"Error parsing product {getattr(p, 'id', '?')}: {pe}")

        except Exception as e:
            logger.exception(f"Error querying products in webapp_bootstrap: {e}")

        # Fallback generic brands and tags if none found yet
        if not brands_set:
            brands_set.update(["برند نمونه الف", "برند نمونه ب", "برند نمونه ج"])
        if not tags_set:
            tags_set.update(["پرفروش", "جدید", "ویژه", "تخفیف"])

        # Shipping Methods
        shipping_methods = []
        try:
            ship_res = await db.execute(
                select(ShippingMethod)
                .where(ShippingMethod.is_active.is_(True))
                .order_by(ShippingMethod.sort_order, ShippingMethod.id)
            )
            shipping_methods = [
                {
                    "id": s.id,
                    "title": s.title or "ارسال",
                    "name": s.title or "ارسال",
                    "cost_irr": s.cost_irr or 0,
                    "formatted_cost": s.formatted_cost
                    if hasattr(s, "formatted_cost")
                    else f"{s.cost_irr or 0:,} تومان",
                    "description": s.description or "",
                }
                for s in ship_res.scalars().all()
            ]
        except Exception as e:
            logger.error(f"Error querying shipping methods in webapp_bootstrap: {e}")

        # Active payment gateways in system
        active_gateways = ["BANK_TRANSFER"]
        try:
            gw_res = await db.execute(
                select(BankCard.gateway_type)
                .where(BankCard.is_active.is_(True))
                .distinct()
            )
            gws = list(gw_res.scalars().all())
            if gws:
                active_gateways = gws
        except Exception as e:
            logger.warning(f"Error querying bank card gateways: {e}")

        # Construct dynamic payment methods list
        payment_methods = [
            {
                "id": "COD",
                "gateway_type": "COD",
                "title_fa": "💵 پرداخت نقدی هنگام تحویل (COD)",
                "title_ar": "💵 الدفع عند الاستلام (نقدًا)",
                "title_en": "💵 Cash on Delivery (COD)",
                "desc_fa": "تسویه نقدی با پیک هنگام تحویل سفارش ناهار",
                "desc_ar": "الدفع نقدًا لمندوب التوصيل عند استلام وجبة الغداء",
                "desc_en": "Pay cash to the courier upon lunch delivery",
                "icon": "ri-hand-coin-line",
                "is_default": True,
            }
        ]
        for gw in active_gateways:
            if gw in ["BANK_TRANSFER", "IRANIAN_CARD"]:
                payment_methods.append(
                    {
                        "id": gw,
                        "gateway_type": gw,
                        "title_fa": "🏦 واریز مستقیم به حساب بنک مسقط (Bank Muscat)"
                        if gw == "BANK_TRANSFER"
                        else "💳 کارت به کارت شتاب (ایران)",
                        "title_ar": "🏦 التحويل البنكي المباشر (بنك مسقط)"
                        if gw == "BANK_TRANSFER"
                        else "💳 بطاقة شتاب المصرفية (إيران)",
                        "title_en": "🏦 Bank Muscat Direct Transfer"
                        if gw == "BANK_TRANSFER"
                        else "💳 Shetab Card-to-Card",
                        "desc_fa": "انتقال وجه از طریق اپلیکیشن یا خودپرداز و ارسال فیش",
                        "desc_ar": "التحويل عبر تطبيق بنك مسقط وإرفاق إشعار التحويل",
                        "desc_en": "Direct transfer via Bank Muscat app & upload slip",
                        "icon": "ri-bank-line",
                        "is_default": False,
                    }
                )
            elif gw == "CRYPTO_WALLET":
                payment_methods.append(
                    {
                        "id": gw,
                        "gateway_type": gw,
                        "title_fa": "💎 پرداخت با رمزارز / تتر (USDT)",
                        "title_ar": "💎 الدفع بالعملات المشفرة (تيزر)",
                        "title_en": "💎 Crypto / USDT Transfer",
                        "desc_fa": "پرداخت با تتر یا رمزارزهای پشتیبانی شده",
                        "desc_ar": "الدفع عبر عملة التيثر أو العملات الرقمية",
                        "desc_en": "Transfer USDT or cryptocurrency",
                        "icon": "ri-copper-coin-line",
                        "is_default": False,
                    }
                )

        global_data = {
            "categories": categories,
            "products": products,
            "brands": list(brands_set),
            "tags": list(tags_set),
            "shipping_methods": shipping_methods,
            "usd_rate": usd_rate,
            "margin_percent": margin_percent,
            "fixed_fee": fixed_fee,
            "eur_rate": eur_rate,
            "active_gateways": active_gateways,
            "payment_methods": payment_methods,
        }
        await cache_set("webapp_bootstrap_global", global_data, expire=300)

    # User Profile (Wallet, Loyalty Points, Wholesale status, and Saved Shipping details)
    user_info = {
        "wallet_balance_irr": 0,
        "loyalty_points": 0,
        "customer_type": "RETAIL",
        "is_wholesale": False,
        "full_name": "",
        "phone_number": "",
        "address": "",
        "postal_code": "",
        "preferred_currency": "IRT",
        "username": "",
    }
    # Only expose sensitive user profile data if authenticated via Telegram Mini App initData
    if isinstance(tg_user, dict) and "id" in tg_user:
        auth_tg_id = int(tg_user["id"])
        try:
            u_res = await db.execute(select(User).where(User.telegram_id == auth_tg_id))
            user_obj = u_res.scalar_one_or_none()
            if user_obj:
                c_type = getattr(user_obj, "customer_type", "RETAIL") or "RETAIL"
                user_info = {
                    "wallet_balance_irr": getattr(user_obj, "wallet_balance_irr", 0)
                    or 0,
                    "loyalty_points": getattr(user_obj, "loyalty_points", 0) or 0,
                    "customer_type": str(c_type),
                    "is_wholesale": (str(c_type) == str(CustomerType.WHOLESALE)),
                    "full_name": getattr(user_obj, "full_name", "") or "",
                    "phone_number": getattr(user_obj, "phone_number", "") or "",
                    "address": getattr(user_obj, "address", "") or "",
                    "postal_code": getattr(user_obj, "postal_code", "") or "",
                    "preferred_currency": getattr(user_obj, "preferred_currency", "IRT")
                    or "IRT",
                    "username": getattr(user_obj, "username", "") or "",
                }
        except Exception as e:
            logger.warning(f"Error loading user profile for tg_id {auth_tg_id}: {e}")

    # Loyalty & Gamification configuration
    loyalty_config = await get_loyalty_config(db)

    # Wishlist Product IDs
    wishlist_ids = []
    if clean_tg_id:
        try:
            w_res = await db.execute(
                select(WishlistItem.product_id)
                .join(User, User.id == WishlistItem.user_id)
                .where(User.telegram_id == clean_tg_id)
            )
            wishlist_ids = [r[0] for r in w_res.all()]
        except Exception as e:
            logger.warning(f"Error querying wishlist for tg_id {clean_tg_id}: {e}")

    response = JSONResponse(
        {
            "categories": categories,
            "brands": sorted(list(brands_set)),
            "tags": sorted(list(tags_set)),
            "products": products,
            "shipping_methods": shipping_methods,
            "usd_rate": usd_rate,
            "eur_rate": eur_rate,
            "margin_percent": margin_percent,
            "active_gateways": active_gateways,
            "payment_methods": payment_methods,
            "loyalty_config": loyalty_config,
            "user": user_info,
            "wishlist_ids": wishlist_ids,
        }
    )
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


class WebAppWishlistToggleRequest(BaseModel):
    product_id: int
    telegram_id: Optional[int] = None


@router.post("/api/webapp/wishlist/toggle")
async def webapp_wishlist_toggle(
    payload: WebAppWishlistToggleRequest,
    db: AsyncSession = Depends(get_db),
    tg_user: Optional[dict] = Depends(get_current_webapp_user),
):
    """Toggle a product in wishlist from Telegram Mini App"""
    tg_id = None
    if isinstance(tg_user, dict) and "id" in tg_user:
        tg_id = int(tg_user["id"])
    elif payload.telegram_id:
        tg_id = int(payload.telegram_id)

    if not tg_id:
        raise HTTPException(status_code=400, detail="شناسه تلگرام یافت نشد")

    u_res = await db.execute(select(User).where(User.telegram_id == tg_id))
    user = u_res.scalar_one_or_none()
    if not user:
        user = User(telegram_id=tg_id, customer_type=CustomerType.RETAIL.value)
        db.add(user)
        await db.flush()

    res = await db.execute(
        select(WishlistItem).where(
            WishlistItem.user_id == user.id,
            WishlistItem.product_id == payload.product_id,
        )
    )
    existing = res.scalar_one_or_none()
    if existing:
        await db.delete(existing)
        await db.commit()
        in_wishlist = False
    else:
        new_item = WishlistItem(user_id=user.id, product_id=payload.product_id)
        db.add(new_item)
        await db.commit()
        in_wishlist = True

    w_res = await db.execute(
        select(WishlistItem.product_id).where(WishlistItem.user_id == user.id)
    )
    updated_ids = [r[0] for r in w_res.all()]
    return {"success": True, "in_wishlist": in_wishlist, "wishlist_ids": updated_ids}


@router.post("/api/webapp/profile")
async def webapp_update_profile(
    payload: WebAppProfileUpdateRequest,
    db: AsyncSession = Depends(get_db),
    tg_user: Optional[dict] = Depends(get_current_webapp_user),
):
    """Save or update user contact & shipping info from Telegram Mini App Profile tab"""
    if not tg_user or not isinstance(tg_user, dict) or "id" not in tg_user:
        raise HTTPException(
            status_code=401,
            detail="برای ویرایش مشخصات در مینی‌اپ، احراز هویت تلگرام الزامی است.",
        )

    effective_tg_id = int(tg_user["id"])
    if payload.telegram_id and payload.telegram_id != effective_tg_id:
        raise HTTPException(status_code=403, detail="عدم تطابق شناسه کاربری تلگرام")

    u_res = await db.execute(select(User).where(User.telegram_id == effective_tg_id))
    user = u_res.scalar_one_or_none()

    curr = (payload.preferred_currency or "IRT").upper()
    if curr not in ["IRT", "USD", "EUR"]:
        curr = "IRT"

    if not user:
        user = User(
            telegram_id=effective_tg_id,
            username=tg_user.get("username")
            if isinstance(tg_user, dict)
            else payload.username,
            full_name=payload.full_name,
            phone_number=payload.phone_number,
            address=payload.address,
            postal_code=payload.postal_code,
            preferred_currency=curr,
            customer_type=str(CustomerType.RETAIL),
            wallet_balance_irr=0,
        )
        db.add(user)
    else:
        if payload.full_name is not None:
            user.full_name = payload.full_name.strip()
        if payload.phone_number is not None:
            user.phone_number = payload.phone_number.strip()
        if payload.address is not None:
            user.address = payload.address.strip()
        if payload.postal_code is not None:
            user.postal_code = payload.postal_code.strip()
        if payload.preferred_currency is not None:
            user.preferred_currency = curr
        if payload.username and not user.username:
            user.username = payload.username

    await db.commit()
    await db.refresh(user)

    c_type = getattr(user, "customer_type", "RETAIL") or "RETAIL"
    return JSONResponse(
        {
            "success": True,
            "message": "اطلاعات با موفقیت ذخیره شد",
            "user": {
                "telegram_id": user.telegram_id,
                "username": user.username or "",
                "full_name": user.full_name or "",
                "phone_number": user.phone_number or "",
                "address": user.address or "",
                "postal_code": user.postal_code or "",
                "preferred_currency": user.preferred_currency or "IRT",
                "wallet_balance_irr": user.wallet_balance_irr or 0,
                "customer_type": str(c_type),
                "is_wholesale": (str(c_type) == str(CustomerType.WHOLESALE)),
            },
        }
    )


@router.get("/api/webapp/orders")
async def webapp_get_orders(
    telegram_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    tg_user: Optional[dict] = Depends(get_current_webapp_user),
):
    """Retrieve customer's order history and statuses for Telegram Mini App"""
    if not tg_user or not isinstance(tg_user, dict) or "id" not in tg_user:
        raise HTTPException(
            status_code=401,
            detail="برای مشاهده سوابق سفارشات در مینی‌اپ، احراز هویت تلگرام الزامی است.",
        )

    clean_tg_id = int(tg_user["id"])

    u_res = await db.execute(select(User).where(User.telegram_id == clean_tg_id))
    user = u_res.scalar_one_or_none()
    if not user:
        return JSONResponse({"success": True, "orders": []})

    orders_res = await db.execute(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.bank_card))
        .where(Order.user_id == user.id)
        .order_by(desc(Order.created_at))
        .limit(20)
    )
    orders = orders_res.scalars().all()

    # Get active bank card fallback if pending order needs card details
    c_res = await db.execute(
        select(BankCard)
        .where(BankCard.is_active.is_(True))
        .order_by(BankCard.usage_count.asc())
    )
    active_card = c_res.scalars().first()

    order_list = []
    for o in orders:
        j_date = ""
        if o.created_at:
            try:
                j_date = jdatetime.datetime.fromgregorian(
                    datetime=o.created_at
                ).strftime("%Y/%m/%d %H:%M")
            except Exception:
                j_date = str(o.created_at)[:16]

        st_title = (
            OrderStatus(o.status).fa_title
            if o.status in OrderStatus.__members__
            else o.status
        )

        # Card details for payment if PENDING_PAYMENT
        card_info = None
        if o.status == OrderStatus.PENDING_PAYMENT.value:
            card_obj = o.bank_card or active_card
            if card_obj:
                card_info = {
                    "gateway_type": card_obj.gateway_type,
                    "gateway_title": card_obj.gateway_title_fa,
                    "bank_name": card_obj.bank_name,
                    "cardholder_name": card_obj.cardholder_name,
                    "card_number": card_obj.formatted_card_number,
                    "raw_number": card_obj.card_number,
                    "iban": card_obj.iban,
                    "instructions": card_obj.instructions,
                }

        items_data = []
        for it in o.items:
            items_data.append(
                {
                    "product_title": it.product_title,
                    "variation_title": it.variation_title or "",
                    "quantity": it.quantity,
                    "unit_price_irr": it.unit_price_irr,
                    "total_price_irr": it.total_price_irr,
                }
            )

        order_list.append(
            {
                "id": o.id,
                "order_number": o.order_number,
                "status": o.status,
                "status_title": st_title,
                "total_amount_irr": o.total_amount_irr,
                "items_total_irr": o.items_total_irr,
                "shipping_cost_irr": o.shipping_cost_irr,
                "shipping_method_title": o.shipping_method_title or "ارسال عادی",
                "discount_amount_irr": o.discount_amount_irr,
                "wallet_paid_amount_irr": o.wallet_paid_amount_irr,
                "currency": o.currency,
                "total_amount_currency": o.total_amount_currency,
                "created_at": j_date,
                "reject_reason": o.reject_reason,
                "tracking_code": getattr(o, "tracking_code", None),
                "delivery_type": getattr(o, "delivery_type", "POST") or "POST",
                "courier_phone": getattr(o, "courier_phone", None),
                "courier_name": getattr(o, "courier_name", None),
                "pickup_address": getattr(o, "pickup_address", None),
                "pickup_hours": getattr(o, "pickup_hours", None),
                "shipping_note": getattr(o, "shipping_note", None),
                "shipping_full_name": o.shipping_full_name or "",
                "shipping_phone": o.shipping_phone or "",
                "shipping_address": o.shipping_address or "",
                "shipping_postal_code": o.shipping_postal_code or "",
                "items": items_data,
                "bank_card": card_info,
            }
        )

    return JSONResponse({"success": True, "orders": order_list})


@router.post("/api/webapp/order")
async def webapp_create_order(
    payload: WebAppOrderCreateRequest,
    db: AsyncSession = Depends(get_db),
    tg_user: Optional[dict] = Depends(get_current_webapp_user),
):
    """Create order from Telegram Mini App, support wallet payment and coupons"""
    if not payload.items:
        raise HTTPException(status_code=400, detail="سبد خرید خالی است")

    for it in payload.items:
        if not isinstance(it.quantity, int) or it.quantity < 1 or it.quantity > 100:
            raise HTTPException(
                status_code=400,
                detail="تعداد سفارش هر کالا باید عددی بین ۱ تا ۱۰۰ باشد.",
            )

    try:
        # Validate stock
        cart_tuples = [
            (it.product_id, it.quantity, it.variation_id) for it in payload.items
        ]
        is_valid, err_msg = await check_cart_stock(db, cart_tuples)
        if not is_valid:
            raise HTTPException(status_code=400, detail=err_msg)

        # Find or create User
        # Security: telegram_id is ONLY trusted when cryptographically verified by
        # Telegram initData (tg_user). Accepting payload.telegram_id without initData
        # would allow any caller to create orders attributed to any Telegram user.
        effective_tg_id = (
            tg_user["id"]
            if isinstance(tg_user, dict) and "id" in tg_user
            else (payload.telegram_id or 0)
        )
        clean_phone = (payload.phone or "").strip()
        user = None
        if effective_tg_id > 0:
            u_res = await db.execute(
                select(User).where(User.telegram_id == effective_tg_id)
            )
            user = u_res.scalar_one_or_none()

        if not user and clean_phone:
            u_res = await db.execute(
                select(User).where(User.phone_number == clean_phone)
            )
            user = u_res.scalars().first()
            if (
                user
                and effective_tg_id > 0
                and (not user.telegram_id or user.telegram_id <= 0)
            ):
                user.telegram_id = effective_tg_id

        referrer_id = None
        if payload.referrer_code and payload.referrer_code.strip():
            ref_raw = payload.referrer_code.strip()
            if ref_raw.startswith("ref_"):
                ref_raw = ref_raw[4:]
            found_ref = None
            if ref_raw.isdigit():
                ref_int = int(ref_raw)
                ref_q = await db.execute(
                    select(User).where(
                        (User.telegram_id == ref_int)
                        | (User.id == ref_int)
                        | (User.referral_code == ref_raw)
                    )
                )
                found_ref = ref_q.scalar_one_or_none()
            else:
                ref_q = await db.execute(
                    select(User).where(User.referral_code == ref_raw)
                )
                found_ref = ref_q.scalar_one_or_none()

            if found_ref and (
                not effective_tg_id or found_ref.telegram_id != effective_tg_id
            ):
                referrer_id = found_ref.id

        if not user:
            if effective_tg_id > 0:
                assigned_tg_id = effective_tg_id
            else:
                seed = f"guest_{clean_phone}_{uuid.uuid4().hex}"
                assigned_tg_id = -int(hashlib.md5(seed.encode()).hexdigest()[:12], 16)

            user = User(
                telegram_id=assigned_tg_id,
                username=tg_user.get("username")
                if isinstance(tg_user, dict)
                else payload.username,
                full_name=payload.customer_name,
                phone_number=clean_phone,
                address=payload.address,
                postal_code=payload.postal_code,
                preferred_currency=(payload.currency or "IRT").upper(),
                customer_type=CustomerType.RETAIL.value,
                referrer_id=referrer_id,
                is_blocked=False,
                wallet_balance_irr=0,
            )
            db.add(user)
            await db.flush()
        else:
            # Only update existing user profile if authenticated via Telegram initData
            if (
                isinstance(tg_user, dict)
                and "id" in tg_user
                and user.telegram_id == int(tg_user["id"])
            ):
                if payload.customer_name:
                    user.full_name = payload.customer_name
                if clean_phone:
                    user.phone_number = clean_phone
                if payload.address:
                    user.address = payload.address
                if payload.postal_code:
                    user.postal_code = payload.postal_code
                if payload.currency:
                    user.preferred_currency = payload.currency.upper()
            if user.customer_type is None:
                user.customer_type = CustomerType.RETAIL.value
            if user.wallet_balance_irr is None:
                user.wallet_balance_irr = 0
            if user.is_blocked is None:
                user.is_blocked = False
            if not user.referrer_id and referrer_id and user.id != referrer_id:
                user.referrer_id = referrer_id
            if effective_tg_id > 0 and (not user.telegram_id or user.telegram_id <= 0):
                user.telegram_id = effective_tg_id

        is_user_wholesale = (
            str(user.customer_type).upper() == CustomerType.WHOLESALE.value
        )

        # Calculate item totals & resolve wholesale pricing
        items_total = 0
        order_has_wholesale = False
        resolved_items = []

        for item in payload.items:
            p = await db.get(Product, item.product_id)
            if not p or not p.is_active:
                raise HTTPException(
                    status_code=400, detail="کالای انتخاب شده دیگر فعال نیست"
                )
            if p.is_sale_upcoming:
                raise HTTPException(
                    status_code=400,
                    detail=f"فروش محصول «{p.title}» هنوز آغاز نشده است و خرید آن قفل است.",
                )
            if getattr(p, "is_catalog", False):
                raise HTTPException(
                    status_code=400,
                    detail=f"محصول «{p.title}» در حالت کاتالوگ است و باید از طریق استعلام سفارش داده شود.",
                )

            var_obj = None
            if item.variation_id:
                var_obj = await db.get(ProductVariation, item.variation_id)
                if not var_obj or not var_obj.is_active:
                    raise HTTPException(
                        status_code=400, detail="ویژگی انتخابی کالا دیگر در دسترس نیست"
                    )

                # Check wholesale condition
                min_q = var_obj.min_wholesale_quantity or 1
                ws_price = var_obj.wholesale_price_irr
                is_item_wholesale = (is_user_wholesale or item.quantity >= min_q) and (
                    ws_price is not None and ws_price > 0
                )
                unit_price = (
                    ws_price if is_item_wholesale else (var_obj.current_price_irr or 0)
                )
                unit_price = unit_price or 0
                title = f"{p.title} ({var_obj.title})"
            else:
                min_q = p.min_wholesale_quantity or 1
                ws_price = p.wholesale_price_irr
                is_item_wholesale = (is_user_wholesale or item.quantity >= min_q) and (
                    ws_price is not None and ws_price > 0
                )
                unit_price = (
                    ws_price if is_item_wholesale else (p.current_price_irr or 0)
                )
                unit_price = unit_price or 0
                title = p.title

            if is_item_wholesale:
                order_has_wholesale = True

            subtotal = int(unit_price * item.quantity)
            items_total += subtotal
            resolved_items.append(
                {
                    "product": p,
                    "variation": var_obj,
                    "title": title,
                    "quantity": item.quantity,
                    "unit_price": unit_price,
                    "subtotal": subtotal,
                    "is_wholesale": is_item_wholesale,
                    "scheduled_day": item.scheduled_day,
                    "scheduled_date": item.scheduled_date,
                }
            )

        # Resolve shipping method
        shipping_cost = 0
        shipping_title = "ارسال عادی"
        resolved_shipping_id = None
        if payload.shipping_method_id:
            ship_method = await db.get(ShippingMethod, payload.shipping_method_id)
            if ship_method and ship_method.is_active:
                shipping_cost = ship_method.cost_irr
                shipping_title = ship_method.title
                resolved_shipping_id = ship_method.id

        # Apply Coupon if present
        coupon_id = None
        coupon_code = None
        discount_amount = 0
        if payload.coupon_code and payload.coupon_code.strip():
            c_code = payload.coupon_code.strip().upper()
            c_res = await db.execute(select(Coupon).where(Coupon.code == c_code))
            coupon = c_res.scalar_one_or_none()
            if coupon:
                is_c_valid, c_msg = coupon.is_valid(items_total)
                if is_c_valid:
                    calc_disc = coupon.calculate_discount(items_total)
                    if calc_disc > 0:
                        discount_amount = calc_disc
                        coupon_id = coupon.id
                        coupon_code = coupon.code
                        coupon.used_count += 1
                else:
                    logger.info(
                        f"Coupon {c_code} invalid for total {items_total}: {c_msg}"
                    )

        total_after_discount = max(0, items_total - discount_amount)
        final_bill_irr = total_after_discount + shipping_cost

        # Wallet payment deduction
        wallet_paid = 0
        current_wallet = user.wallet_balance_irr or 0
        if payload.use_wallet and current_wallet > 0:
            if not tg_user or "id" not in tg_user or user.telegram_id != tg_user["id"]:
                raise HTTPException(
                    status_code=401,
                    detail="برای استفاده از موجودی کیف پول، ورود از طریق مینی‌اپ تلگرام الزامی است.",
                )
            full_stmt = (
                update(User)
                .where(User.id == user.id, User.wallet_balance_irr >= final_bill_irr)
                .values(wallet_balance_irr=User.wallet_balance_irr - final_bill_irr)
            )
            full_res = await db.execute(full_stmt)
            if full_res.rowcount > 0:
                wallet_paid = final_bill_irr
                user.wallet_balance_irr = (user.wallet_balance_irr or 0) - wallet_paid
            else:
                u_fresh = await db.get(User, user.id)
                curr_bal = (u_fresh.wallet_balance_irr or 0) if u_fresh else 0
                if 0 < curr_bal < final_bill_irr:
                    part_stmt = (
                        update(User)
                        .where(User.id == user.id, User.wallet_balance_irr == curr_bal)
                        .values(wallet_balance_irr=0)
                    )
                    part_res = await db.execute(part_stmt)
                    if part_res.rowcount > 0:
                        wallet_paid = curr_bal
                        user.wallet_balance_irr = 0

        remaining_to_pay_irr = final_bill_irr - wallet_paid
        is_fully_paid_by_wallet = remaining_to_pay_irr == 0 and wallet_paid > 0

        currency = (payload.currency or "IRT").upper()
        gateway_type = payload.gateway_type or (
            "IRANIAN_CARD" if currency == "IRT" else "PAYPAL"
        )

        usd_rate, _, _ = await get_pricing_config(db)
        eur_rate = await get_eur_rate(db)

        if currency == "USD":
            currency_amount = round(remaining_to_pay_irr / (usd_rate or 1.0), 2)
        elif currency == "EUR":
            currency_amount = round(remaining_to_pay_irr / (eur_rate or 1.0), 2)
        else:
            currency_amount = 0.0

        card = None
        if not is_fully_paid_by_wallet and gateway_type not in ["COD", "WALLET"]:
            card = await get_next_payment_account(db, gateway_type=gateway_type)
            if not card and gateway_type == "BANK_TRANSFER":
                card = await get_next_payment_account(db, gateway_type="IRANIAN_CARD")
            if not card and gateway_type not in ["COD", "WALLET"]:
                # If no payment card found, fallback to Bank Muscat or COD
                pass

        order_num = f"ORD-{uuid.uuid4().hex[:8].upper()}"
        clean_loc_url = (
            sanitize_text(payload.location_url, max_length=500)
            if payload.location_url
            else None
        )
        if (
            not clean_loc_url
            and payload.latitude is not None
            and payload.longitude is not None
        ):
            clean_loc_url = (
                f"https://www.google.com/maps?q={payload.latitude},{payload.longitude}"
            )

        is_cod = gateway_type == "COD"
        new_order = Order(
            order_number=order_num,
            user_id=user.id,
            bank_card_id=card.id if card else None,
            currency=currency,
            payment_gateway_type="COD"
            if is_cod
            else (
                "WALLET"
                if is_fully_paid_by_wallet
                else (card.gateway_type if card else gateway_type)
            ),
            payment_account_identifier="الدفع عند الاستلام (Cash/Card on Delivery)"
            if is_cod
            else (
                "کیف پول کاربر"
                if is_fully_paid_by_wallet
                else (card.card_number if card else "")
            ),
            total_amount_currency=currency_amount,
            items_total_irr=items_total,
            discount_amount_irr=discount_amount,
            coupon_id=coupon_id,
            coupon_code=coupon_code,
            wallet_paid_amount_irr=wallet_paid,
            shipping_cost_irr=shipping_cost,
            shipping_method_id=resolved_shipping_id,
            shipping_method_title=shipping_title,
            delivery_type=infer_delivery_type_from_title(shipping_title),
            shipping_latitude=payload.latitude,
            shipping_longitude=payload.longitude,
            shipping_location_url=clean_loc_url,
            total_amount_irr=final_bill_irr,
            is_wholesale=order_has_wholesale,
            status=OrderStatus.PENDING_APPROVAL.value
            if (is_fully_paid_by_wallet or is_cod)
            else OrderStatus.PENDING_PAYMENT.value,
            shipping_full_name=payload.customer_name,
            shipping_phone=clean_phone,
            shipping_address=payload.address,
            shipping_postal_code=payload.postal_code,
            delivery_shift=payload.delivery_shift or "DAILY_LUNCH_12_15",
        )
        db.add(new_order)
        await db.flush()

        if wallet_paid > 0:
            w_tx = WalletTransaction(
                user_id=user.id,
                amount_irr=-wallet_paid,
                balance_after_irr=user.wallet_balance_irr,
                tx_type=WalletTransactionType.ORDER_PAYMENT.value,
                order_id=new_order.id,
                description=f"کسر از کیف پول برای سفارش {order_num}",
            )
            db.add(w_tx)

        for item in resolved_items:
            db.add(
                OrderItem(
                    order_id=new_order.id,
                    product_id=item["product"].id,
                    variation_id=item["variation"].id
                    if item.get("variation")
                    else None,
                    variation_title=item["variation"].title
                    if item.get("variation")
                    else None,
                    product_title=item["title"],
                    quantity=item["quantity"],
                    unit_price_irr=item["unit_price"],
                    total_price_irr=item["subtotal"],
                    is_wholesale_price=item.get("is_wholesale", False),
                    scheduled_day=item.get("scheduled_day"),
                    scheduled_date=item.get("scheduled_date"),
                )
            )

        await db.commit()

        if is_fully_paid_by_wallet or is_cod:
            try:
                await send_new_order_alert(bot, db, new_order.id)
            except Exception as e:
                logger.warning(f"Could not send new order alert: {e}")

            if is_fully_paid_by_wallet:
                return JSONResponse(
                    {
                        "success": True,
                        "paid_by_wallet": True,
                        "is_cod": False,
                        "order_id": new_order.id,
                        "order_number": new_order.order_number,
                        "items_total": items_total,
                        "discount_amount": discount_amount,
                        "wallet_paid": wallet_paid,
                        "shipping_cost": shipping_cost,
                        "final_total": final_bill_irr,
                        "message": "سفارش شما با موفقیت از محل کیف پول پرداخت گردید و ثبت شد.",
                    }
                )
            elif is_cod:
                return JSONResponse(
                    {
                        "success": True,
                        "paid_by_wallet": False,
                        "is_cod": True,
                        "order_id": new_order.id,
                        "order_number": new_order.order_number,
                        "items_total": items_total,
                        "discount_amount": discount_amount,
                        "wallet_paid": 0,
                        "shipping_cost": shipping_cost,
                        "final_total": final_bill_irr,
                        "message": "تم استلام طلبكم بنجاح! سيتم الدفع نقداً أو بالبطاقة عند الاستلام. / سفارش شما ثبت شد و هنگام تحویل تسویه می‌گردد.",
                    }
                )

        return JSONResponse(
            {
                "success": True,
                "paid_by_wallet": False,
                "order_id": new_order.id,
                "order_number": new_order.order_number,
                "items_total": items_total,
                "discount_amount": discount_amount,
                "wallet_paid": wallet_paid,
                "remaining_to_pay": remaining_to_pay_irr,
                "shipping_cost": shipping_cost,
                "shipping_title": shipping_title,
                "final_total": final_bill_irr,
                "currency": currency,
                "currency_amount": currency_amount,
                "is_cod": is_cod,
                "bank_card": {
                    "gateway_type": card.gateway_type,
                    "gateway_title": card.gateway_title_fa,
                    "bank_name": card.bank_name,
                    "cardholder_name": card.cardholder_name,
                    "card_number": card.formatted_card_number,
                    "raw_number": card.card_number,
                    "iban": card.iban,
                    "instructions": card.instructions,
                }
                if card
                else None,
            }
        )
    except HTTPException:
        await db.rollback()
        raise
    except Exception as e:
        await db.rollback()
        logger.exception(f"Unexpected error in webapp_create_order: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"خطا در ثبت سفارش: {str(e)}",
        )


@router.post("/api/webapp/upload-receipt")
async def webapp_upload_receipt(
    order_id: int = Form(...),
    receipt: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    tg_user: Optional[dict] = Depends(get_current_webapp_user),
):
    """Upload payment receipt for order created via Mini App"""
    try:
        order_res = await db.execute(
            select(Order).options(selectinload(Order.user)).where(Order.id == order_id)
        )
        order = order_res.scalar_one_or_none()
        if not order:
            raise HTTPException(status_code=404, detail="سفارش یافت نشد")

        if order.status not in [
            OrderStatus.PENDING_PAYMENT.value,
            OrderStatus.PENDING_APPROVAL.value,
        ]:
            raise HTTPException(
                status_code=400,
                detail="امکان ارسال فیش برای این سفارش با وضعیت فعلی وجود ندارد.",
            )

        # Ownership check for Telegram Mini App users
        if not tg_user or not isinstance(tg_user, dict) or "id" not in tg_user:
            raise HTTPException(
                status_code=401,
                detail="برای ارسال فیش در مینی‌اپ، احراز هویت تلگرام الزامی است.",
            )

        user_tg_id = int(tg_user["id"])
        order_tg_id = order.user.telegram_id if order.user else None
        if not order_tg_id or order_tg_id != user_tg_id:
            raise HTTPException(status_code=403, detail="عدم دسترسی به این سفارش")

        content = await receipt.read()
        if not is_valid_image(content):
            raise HTTPException(
                status_code=400,
                detail="فایل نامعتبر است. فقط تصاویر قابل قبول هستند (JPG, PNG, WEBP, HEIC).",
            )

        # Reset cursor for future reads if needed
        await receipt.seek(0)

        # Save receipt image safely
        fname = receipt.filename or ""
        ext = os.path.splitext(fname)[1].lower()
        if ext not in [".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"]:
            ext = ".jpg"

        unique_name = f"receipt_{uuid.uuid4().hex[:10]}{ext}"
        receipt_dir = settings.UPLOAD_DIR / "receipts"
        receipt_dir.mkdir(parents=True, exist_ok=True)
        save_path = receipt_dir / unique_name

        async with aiofiles.open(save_path, "wb") as f:
            await f.write(content)

        order.receipt_image_url = str(save_path)
        order.status = OrderStatus.PENDING_APPROVAL.value
        await db.commit()

        # Send notifications to Telegram Supergroup
        try:
            await send_new_order_alert(bot, db, order.id)
        except Exception as e:
            logger.warning(f"Could not send new order alert for order {order.id}: {e}")

        try:
            await send_receipt_for_approval(bot, db, order.id)
        except Exception as e:
            logger.warning(
                f"Could not send receipt for approval for order {order.id}: {e}"
            )

        return JSONResponse(
            {
                "success": True,
                "order_number": order.order_number,
                "message": "فیش پرداخت با موفقیت ثبت شد و در حال بررسی توسط بخش مالی می‌باشد.",
            }
        )
    except HTTPException:
        await db.rollback()
        raise
    except Exception as e:
        await db.rollback()
        logger.exception(f"Unexpected error in webapp_upload_receipt: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"خطا در بارگذاری فیش پرداخت: {str(e)}",
        )


from app.models.ticket import (
    Ticket,
    TicketMessage,
    TicketStatus,
    TicketPriority,
    TicketSenderType,
)
from app.models.review import Review
from app.services.cache import cache_get, cache_set

# ==========================================
# Ticketing API for Mini App
# ==========================================


@router.get("/api/webapp/tickets")
async def webapp_get_tickets(
    db: AsyncSession = Depends(get_db),
    tg_user: Optional[dict] = Depends(get_current_webapp_user),
):
    """Get list of tickets for the current user"""
    if not tg_user or "id" not in tg_user:
        raise HTTPException(status_code=401, detail="Unauthorized")

    res = await db.execute(select(User).where(User.telegram_id == tg_user["id"]))
    user = res.scalar_one_or_none()
    if not user:
        return []

    res = await db.execute(
        select(Ticket)
        .where(Ticket.user_id == user.id)
        .order_by(desc(Ticket.updated_at))
    )
    tickets = res.scalars().all()

    return [
        {
            "id": t.id,
            "subject": t.subject,
            "status": t.status,
            "priority": t.priority,
            "created_at": t.created_at.strftime("%Y-%m-%d %H:%M"),
            "updated_at": t.updated_at.strftime("%Y-%m-%d %H:%M"),
        }
        for t in tickets
    ]


@router.post("/api/webapp/tickets")
async def webapp_create_ticket(
    subject: str = Form(...),
    message: str = Form(...),
    priority: str = Form("MEDIUM"),
    db: AsyncSession = Depends(get_db),
    tg_user: Optional[dict] = Depends(get_current_webapp_user),
):
    """Create a new support ticket"""
    if not tg_user or "id" not in tg_user:
        raise HTTPException(status_code=401, detail="Unauthorized")

    res = await db.execute(select(User).where(User.telegram_id == tg_user["id"]))
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    new_ticket = Ticket(
        user_id=user.id,
        subject=subject.strip(),
        priority=priority
        if priority in TicketPriority.__members__
        else TicketPriority.MEDIUM.value,
    )
    db.add(new_ticket)
    await db.commit()
    await db.refresh(new_ticket)

    first_message = TicketMessage(
        ticket_id=new_ticket.id,
        sender_type=TicketSenderType.USER.value,
        message=message.strip(),
    )
    db.add(first_message)
    await db.commit()

    return {"status": "success", "ticket_id": new_ticket.id}


@router.get("/api/webapp/tickets/{ticket_id}")
async def webapp_get_ticket_details(
    ticket_id: int,
    db: AsyncSession = Depends(get_db),
    tg_user: Optional[dict] = Depends(get_current_webapp_user),
):
    """Get ticket details and messages"""
    if not tg_user or "id" not in tg_user:
        raise HTTPException(status_code=401, detail="Unauthorized")

    res = await db.execute(select(User).where(User.telegram_id == tg_user["id"]))
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    res = await db.execute(
        select(Ticket)
        .options(selectinload(Ticket.messages))
        .where(Ticket.id == ticket_id, Ticket.user_id == user.id)
    )
    ticket = res.scalar_one_or_none()

    if not ticket:
        raise HTTPException(status_code=404, detail="تیکت پیدا نشد")

    messages = sorted(ticket.messages, key=lambda m: m.created_at)

    return {
        "id": ticket.id,
        "subject": ticket.subject,
        "status": ticket.status,
        "priority": ticket.priority,
        "created_at": ticket.created_at.strftime("%Y-%m-%d %H:%M"),
        "messages": [
            {
                "sender_type": m.sender_type,
                "sender_name": m.sender_admin_name
                if m.sender_type == "ADMIN"
                else "شما",
                "message": m.message,
                "created_at": m.created_at.strftime("%Y-%m-%d %H:%M"),
            }
            for m in messages
        ],
    }


@router.post("/api/webapp/tickets/{ticket_id}/reply")
async def webapp_reply_ticket(
    ticket_id: int,
    message: str = Form(...),
    db: AsyncSession = Depends(get_db),
    tg_user: Optional[dict] = Depends(get_current_webapp_user),
):
    """Reply to a ticket from the user side"""
    if not tg_user or "id" not in tg_user:
        raise HTTPException(status_code=401, detail="Unauthorized")

    res = await db.execute(select(User).where(User.telegram_id == tg_user["id"]))
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    res = await db.execute(
        select(Ticket).where(Ticket.id == ticket_id, Ticket.user_id == user.id)
    )
    ticket = res.scalar_one_or_none()

    if not ticket:
        raise HTTPException(status_code=404, detail="تیکت پیدا نشد")

    if ticket.status == TicketStatus.CLOSED.value:
        raise HTTPException(status_code=400, detail="این تیکت بسته شده است")

    new_msg = TicketMessage(
        ticket_id=ticket.id,
        sender_type=TicketSenderType.USER.value,
        message=message.strip(),
    )
    db.add(new_msg)

    ticket.updated_at = jdatetime.datetime.now().togregorian()
    await db.commit()

    return {"status": "success"}


# ==========================================
# Gamification & Reviews API
# ==========================================


@router.post("/api/webapp/wallet/redeem-points")
async def redeem_loyalty_points(
    points: int = Form(...),
    db: AsyncSession = Depends(get_db),
    tg_user: Optional[dict] = Depends(get_current_webapp_user),
):
    """Redeem loyalty points for wallet balance based on active loyalty configuration"""
    if not tg_user or "id" not in tg_user:
        raise HTTPException(status_code=401, detail="Unauthorized")

    if points <= 0:
        raise HTTPException(status_code=400, detail="تعداد امتیاز نامعتبر است")

    config = await get_loyalty_config(db)
    if not config.get("enabled", True):
        raise HTTPException(
            status_code=400,
            detail="باشگاه مشتریان و سیستم امتیازدهی در حال حاضر غیرفعال است",
        )

    min_pts = config.get("min_redeem_points", 10)
    if points < min_pts:
        raise HTTPException(
            status_code=400,
            detail=f"حداقل امتیاز مجاز برای تبدیل، {min_pts} امتیاز می‌باشد",
        )

    res = await db.execute(select(User).where(User.telegram_id == tg_user["id"]))
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="کاربر یافت نشد")

    user_pts = getattr(user, "loyalty_points", 0) or 0
    if user_pts < points:
        raise HTTPException(
            status_code=400, detail="امتیاز شما برای این عملیات کافی نیست"
        )

    conversion_rate = config.get("point_value_irr", 1000)
    added_balance = points * conversion_rate

    user.loyalty_points = user_pts - points
    user.wallet_balance_irr = (
        getattr(user, "wallet_balance_irr", 0) or 0
    ) + added_balance

    tx = WalletTransaction(
        user_id=user.id,
        transaction_type=WalletTransactionType.DEPOSIT.value,
        amount_irr=added_balance,
        balance_after_irr=user.wallet_balance_irr,
        description=f"تبدیل {points} امتیاز وفاداری (نرخ هر امتیاز: {conversion_rate:,} تومان)",
    )
    db.add(tx)
    await db.commit()

    return {
        "status": "success",
        "new_balance": user.wallet_balance_irr,
        "remaining_points": user.loyalty_points,
        "added_balance": added_balance,
    }


@router.post("/api/webapp/reviews")
async def create_review(
    product_id: int = Form(...),
    rating: int = Form(...),
    comment: str = Form(""),
    db: AsyncSession = Depends(get_db),
    tg_user: Optional[dict] = Depends(get_current_webapp_user),
):
    """Submit a product review"""
    if not tg_user or "id" not in tg_user:
        raise HTTPException(status_code=401, detail="Unauthorized")

    if rating < 1 or rating > 5:
        raise HTTPException(status_code=400, detail="امتیاز باید بین ۱ تا ۵ باشد")

    res = await db.execute(select(User).where(User.telegram_id == tg_user["id"]))
    user = res.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Check if user actually bought this product
    order_check = await db.execute(
        select(OrderItem)
        .join(Order, Order.id == OrderItem.order_id)
        .where(
            Order.user_id == user.id,
            OrderItem.product_id == product_id,
            Order.status.in_(["APPROVED", "SHIPPED"]),
        )
    )
    if not order_check.scalars().first():
        raise HTTPException(
            status_code=400,
            detail="شما تنها می‌توانید روی محصولاتی که خریداری کرده‌اید نظر ثبت کنید.",
        )

    review = Review(
        user_id=user.id, product_id=product_id, rating=rating, comment=comment.strip()
    )
    db.add(review)
    await db.commit()

    return {
        "status": "success",
        "message": "نظر شما ثبت شد و پس از تایید مدیریت نمایش داده می‌شود.",
    }


@router.get("/api/webapp/reviews/{product_id}")
async def get_product_reviews(product_id: int, db: AsyncSession = Depends(get_db)):
    """Get approved reviews for a product"""
    res = await db.execute(
        select(Review)
        .options(selectinload(Review.user))
        .where(Review.product_id == product_id, Review.is_approved == True)
        .order_by(desc(Review.created_at))
    )
    reviews = res.scalars().all()

    return [
        {
            "id": r.id,
            "user_name": r.user.full_name or r.user.username or "کاربر",
            "rating": r.rating,
            "comment": r.comment,
            "created_at": r.created_at.strftime("%Y-%m-%d"),
        }
        for r in reviews
    ]


class WebAppInquiryRequest(BaseModel):
    telegram_id: Optional[int] = None
    username: Optional[str] = None
    customer_name: Optional[str] = None
    phone: Optional[str] = None
    product_id: int
    variation_id: Optional[int] = None
    quantity: int = 1
    notes: Optional[str] = None


@router.post("/api/webapp/inquiry")
async def webapp_submit_inquiry(
    payload: WebAppInquiryRequest,
    db: AsyncSession = Depends(get_db),
    tg_user: Optional[dict] = Depends(get_current_webapp_user),
):
    """Submit a catalog price inquiry from the WebApp"""
    user_tg_id = None
    if isinstance(tg_user, dict) and "id" in tg_user:
        user_tg_id = int(tg_user["id"])
    elif payload.telegram_id:
        user_tg_id = int(payload.telegram_id)

    if not user_tg_id:
        raise HTTPException(status_code=400, detail="شناسه تلگرام کاربر الزامی است.")

    # Find or create user
    res = await db.execute(select(User).where(User.telegram_id == user_tg_id))
    user = res.scalar_one_or_none()
    if not user:
        user = User(
            telegram_id=user_tg_id,
            username=payload.username
            or (tg_user.get("username") if isinstance(tg_user, dict) else None),
            full_name=payload.customer_name
            or (
                f"{tg_user.get('first_name', '')} {tg_user.get('last_name', '')}".strip()
                if isinstance(tg_user, dict)
                else "کاربر مینی‌اپ"
            ),
            phone_number=payload.phone,
        )
        db.add(user)
        await db.flush()
    else:
        if payload.customer_name and not user.full_name:
            user.full_name = payload.customer_name
        if payload.phone and not user.phone_number:
            user.phone_number = payload.phone

    # Product and variation check
    prod_res = await db.execute(select(Product).where(Product.id == payload.product_id))
    product = prod_res.scalar_one_or_none()
    if not product or not product.is_active:
        raise HTTPException(status_code=404, detail="محصول یافت نشد یا غیرفعال است.")

    variation = None
    if payload.variation_id:
        var_res = await db.execute(
            select(ProductVariation).where(ProductVariation.id == payload.variation_id)
        )
        variation = var_res.scalar_one_or_none()

    var_title = variation.title if variation else None
    item_display = f"{product.title} ({var_title})" if var_title else product.title

    import secrets

    order_num = f"INQ-{secrets.token_hex(3).upper()}"

    order = Order(
        order_number=order_num,
        user_id=user.id,
        status=OrderStatus.INQUIRY.value,
        total_amount_irr=0,
        items_total_irr=0,
        shipping_full_name=payload.customer_name or user.full_name,
        shipping_phone=payload.phone or user.phone_number,
        customer_notes=payload.notes or f"استعلام قیمت برای: {item_display}",
    )
    db.add(order)
    await db.flush()

    order_item = OrderItem(
        order_id=order.id,
        product_id=product.id,
        variation_id=payload.variation_id if variation else None,
        product_title=product.title,
        variation_title=var_title,
        quantity=max(1, payload.quantity),
        unit_price_irr=0,
        total_price_irr=0,
    )
    db.add(order_item)

    # Create linked ticket
    from app.models.ticket import (
        Ticket,
        TicketMessage,
        TicketStatus,
        TicketPriority,
        TicketSenderType,
    )

    ticket = Ticket(
        user_id=user.id,
        subject=f"استعلام قیمت سفارش #{order_num} - {item_display}",
        status=TicketStatus.OPEN.value,
        priority=TicketPriority.HIGH.value,
    )
    db.add(ticket)
    await db.flush()

    msg_body = f"سلام، من درخواست استعلام قیمت برای محصول «{item_display}» به تعداد {max(1, payload.quantity)} عدد با شماره پیگیری #{order_num} را ثبت کردم."
    if payload.notes:
        msg_body += f"\nتوضیحات: {payload.notes}"

    ticket_msg = TicketMessage(
        ticket_id=ticket.id, sender_type=TicketSenderType.USER.value, message=msg_body
    )
    db.add(ticket_msg)
    await db.commit()

    # Supergroup notification
    try:
        from app.bot.bot_instance import bot

        await send_new_order_alert(bot, db, order.id)
    except Exception as e:
        logger.warning(f"Failed to send inquiry supergroup alert: {e}")

    return {
        "status": "success",
        "order_number": order_num,
        "order_id": order.id,
        "ticket_id": ticket.id,
        "message": f"درخواست استعلام قیمت برای «{item_display}» با موفقیت ثبت شد.",
    }
