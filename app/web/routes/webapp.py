import os
import uuid
import logging
from pathlib import Path
from typing import List, Optional
import aiofiles
from fastapi import APIRouter, Depends, Request, Form, File, UploadFile, HTTPException, status
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.config import settings
from app.database import get_db
from app.models.product import Category, Product, ProductVariation
from app.models.shipping import ShippingMethod
from app.models.card import BankCard
from app.models.user import User
from app.models.order import Order, OrderItem, OrderStatus
from app.services.currency import get_pricing_config, get_eur_rate
from app.services.round_robin import get_next_bank_card, get_next_payment_account
from app.services.inventory import check_cart_stock
from app.services.reporting import send_new_order_alert, send_receipt_for_approval
from app.bot.bot_instance import bot

logger = logging.getLogger("store_bot.webapp")
router = APIRouter()

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

class WebAppCartItem(BaseModel):
    product_id: int
    variation_id: Optional[int] = None
    quantity: int

class WebAppOrderCreateRequest(BaseModel):
    telegram_id: Optional[int] = None
    username: Optional[str] = None
    customer_name: str
    phone: str
    address: str
    postal_code: Optional[str] = None
    shipping_method_id: Optional[int] = None
    currency: Optional[str] = "IRT"
    gateway_type: Optional[str] = "IRANIAN_CARD"
    items: List[WebAppCartItem]

@router.get("/webapp", response_class=HTMLResponse)
async def webapp_page(request: Request):
    """Serve the Telegram Mini App SPA"""
    return templates.TemplateResponse(
        request=request,
        name="webapp.html",
        context={"request": request, "bot_username": "StoreBot"}
    )

@router.get("/api/webapp/bootstrap")
async def webapp_bootstrap(db: AsyncSession = Depends(get_db)):
    """Fetch initial data for Telegram Mini App: categories, products, shipping methods, rates"""
    # Categories
    cat_res = await db.execute(select(Category).where(Category.is_active.is_(True)).order_by(Category.name))
    categories = [
        {"id": c.id, "name": c.name, "description": c.description}
        for c in cat_res.scalars().all()
    ]

    # Products
    prod_res = await db.execute(
        select(Product)
        .where(Product.is_active.is_(True))
        .order_by(Product.id.desc())
    )
    products = []
    for p in prod_res.scalars().all():
        img_url = p.image_url
        if img_url and not img_url.startswith("http"):
            filename = Path(img_url).name
            img_url = f"/uploads/products/{filename}"

        variations_data = [
            {
                "id": v.id,
                "title": v.title,
                "base_price_usd": v.base_price_usd,
                "current_price_irr": v.current_price_irr,
                "stock_quantity": v.stock_quantity,
                "is_active": v.is_active
            }
            for v in p.variations if v.is_active
        ] if p.is_variable else []

        products.append({
            "id": p.id,
            "title": p.title,
            "brand": p.brand,
            "tags": p.tags,
            "category_id": p.category_id,
            "product_type": p.product_type,
            "is_variable": p.is_variable,
            "min_price_irr": p.min_price_irr,
            "max_price_irr": p.max_price_irr,
            "total_stock": p.total_stock,
            "variations": variations_data,
            "base_price_usd": p.base_price_usd,
            "current_price_irr": p.current_price_irr,
            "stock_quantity": p.stock_quantity,
            "description": p.description,
            "image_url": img_url,
        })

    # Shipping Methods
    ship_res = await db.execute(
        select(ShippingMethod)
        .where(ShippingMethod.is_active.is_(True))
        .order_by(ShippingMethod.sort_order, ShippingMethod.id)
    )
    shipping_methods = [
        {
            "id": s.id,
            "title": s.title,
            "cost_irr": s.cost_irr,
            "formatted_cost": s.formatted_cost,
            "description": s.description
        }
        for s in ship_res.scalars().all()
    ]

    usd_rate, margin_percent, fixed_fee = await get_pricing_config(db)
    eur_rate = await get_eur_rate(db)

    # Active payment gateways in system
    gw_res = await db.execute(select(BankCard.gateway_type).where(BankCard.is_active.is_(True)).distinct())
    active_gateways = list(gw_res.scalars().all())

    return JSONResponse({
        "categories": categories,
        "products": products,
        "shipping_methods": shipping_methods,
        "usd_rate": usd_rate,
        "eur_rate": eur_rate,
        "margin_percent": margin_percent,
        "active_gateways": active_gateways,
    })

@router.post("/api/webapp/order")
async def webapp_create_order(
    payload: WebAppOrderCreateRequest,
    db: AsyncSession = Depends(get_db)
):
    """Create order from Telegram Mini App and assign payment card"""
    if not payload.items:
        raise HTTPException(status_code=400, detail="سبد خرید خالی است")

    # Validate stock
    cart_tuples = [(it.product_id, it.quantity, it.variation_id) for it in payload.items]
    is_valid, err_msg = await check_cart_stock(db, cart_tuples)
    if not is_valid:
        raise HTTPException(status_code=400, detail=err_msg)

    # Calculate item totals
    items_total = 0
    resolved_items = []
    for item in payload.items:
        p = await db.get(Product, item.product_id)
        if not p or not p.is_active:
            raise HTTPException(status_code=400, detail="کالای انتخاب شده دیگر فعال نیست")

        var_obj = None
        if item.variation_id:
            var_obj = await db.get(ProductVariation, item.variation_id)
            if not var_obj or not var_obj.is_active:
                raise HTTPException(status_code=400, detail="ویژگی انتخابی کالا دیگر در دسترس نیست")
            unit_price = var_obj.current_price_irr
            title = f"{p.title} ({var_obj.title})"
        else:
            unit_price = p.current_price_irr
            title = p.title

        subtotal = unit_price * item.quantity
        items_total += subtotal
        resolved_items.append({
            "product": p,
            "variation": var_obj,
            "title": title,
            "quantity": item.quantity,
            "unit_price": unit_price,
            "subtotal": subtotal
        })

    # Resolve shipping method
    shipping_cost = 0
    shipping_title = "ارسال عادی"
    if payload.shipping_method_id:
        ship_method = await db.get(ShippingMethod, payload.shipping_method_id)
        if ship_method and ship_method.is_active:
            shipping_cost = ship_method.cost_irr
            shipping_title = ship_method.title

    final_total = items_total + shipping_cost

    currency = (payload.currency or "IRT").upper()
    gateway_type = payload.gateway_type or ("IRANIAN_CARD" if currency == "IRT" else "PAYPAL")

    usd_rate, _, _ = await get_pricing_config(db)
    eur_rate = await get_eur_rate(db)

    if currency == "USD":
        currency_amount = round(final_total / (usd_rate or 1.0), 2)
    elif currency == "EUR":
        currency_amount = round(final_total / (eur_rate or 1.0), 2)
    else:
        currency_amount = 0.0

    # Assign Round-Robin Payment Account for chosen gateway
    card = await get_next_payment_account(db, gateway_type=gateway_type)
    if not card:
        card = await get_next_payment_account(db, gateway_type="IRANIAN_CARD")
        if not card:
            raise HTTPException(status_code=503, detail="در حال حاضر هیچ حساب فعالی جهت واریز وجود ندارد.")

    # Find or create User
    tg_id = payload.telegram_id or 0
    user = None
    if tg_id > 0:
        u_res = await db.execute(select(User).where(User.telegram_id == tg_id))
        user = u_res.scalar_one_or_none()

    if not user:
        user = User(
            telegram_id=tg_id if tg_id > 0 else None,
            username=payload.username,
            full_name=payload.customer_name,
            phone_number=payload.phone,
            address=payload.address,
            postal_code=payload.postal_code,
            preferred_currency=currency
        )
        db.add(user)
        await db.flush()
    else:
        user.full_name = payload.customer_name
        user.phone_number = payload.phone
        user.address = payload.address
        user.postal_code = payload.postal_code
        user.preferred_currency = currency

    order_num = f"ORD-{uuid.uuid4().hex[:8].upper()}"
    new_order = Order(
        order_number=order_num,
        user_id=user.id,
        bank_card_id=card.id,
        currency=currency,
        payment_gateway_type=card.gateway_type,
        payment_account_identifier=card.card_number,
        total_amount_currency=currency_amount,
        items_total_irr=items_total,
        shipping_cost_irr=shipping_cost,
        shipping_method_id=payload.shipping_method_id,
        shipping_method_title=shipping_title,
        total_amount_irr=final_total,
        status=OrderStatus.PENDING_PAYMENT.value,
        shipping_full_name=payload.customer_name,
        shipping_phone=payload.phone,
        shipping_address=payload.address,
        shipping_postal_code=payload.postal_code,
    )
    db.add(new_order)
    await db.flush()

    for item in resolved_items:
        db.add(OrderItem(
            order_id=new_order.id,
            product_id=item["product"].id,
            variation_id=item["variation"].id if item.get("variation") else None,
            variation_title=item["variation"].title if item.get("variation") else None,
            product_title=item["title"],
            quantity=item["quantity"],
            unit_price_irr=item["unit_price"],
            total_price_irr=item["subtotal"]
        ))

    await db.commit()

    return JSONResponse({
        "success": True,
        "order_id": new_order.id,
        "order_number": new_order.order_number,
        "items_total": items_total,
        "shipping_cost": shipping_cost,
        "shipping_title": shipping_title,
        "final_total": final_total,
        "currency": currency,
        "currency_amount": currency_amount,
        "bank_card": {
            "gateway_type": card.gateway_type,
            "gateway_title": card.gateway_title_fa,
            "bank_name": card.bank_name,
            "cardholder_name": card.cardholder_name,
            "card_number": card.formatted_card_number,
            "raw_number": card.card_number,
            "iban": card.iban,
            "instructions": card.instructions
        }
    })

@router.post("/api/webapp/upload-receipt")
async def webapp_upload_receipt(
    order_id: int = Form(...),
    receipt: UploadFile = File(...),
    db: AsyncSession = Depends(get_db)
):
    """Upload payment receipt for order created via Mini App"""
    order = await db.get(Order, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="سفارش یافت نشد")

    # Save receipt image
    ext = os.path.splitext(receipt.filename)[1] or ".jpg"
    unique_name = f"receipt_{uuid.uuid4().hex[:10]}{ext}"
    receipt_dir = settings.UPLOAD_DIR / "receipts"
    receipt_dir.mkdir(parents=True, exist_ok=True)
    save_path = receipt_dir / unique_name

    async with aiofiles.open(save_path, "wb") as f:
        content = await receipt.read()
        await f.write(content)

    order.receipt_image_url = str(save_path)
    order.status = OrderStatus.PENDING_APPROVAL.value
    await db.commit()

    # Send notifications to Telegram Supergroup
    try:
        await send_new_order_alert(bot, db, order.id)
    except Exception as e:
        logger.warning(f"Could not send new order alert: {e}")

    try:
        await send_receipt_for_approval(bot, db, order.id)
    except Exception as e:
        logger.warning(f"Could not send receipt for approval: {e}")

    return JSONResponse({
        "success": True,
        "order_number": order.order_number,
        "message": "فیش پرداخت با موفقیت ثبت شد و در حال بررسی توسط بخش مالی می‌باشد."
    })
