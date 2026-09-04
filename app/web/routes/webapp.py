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
from app.models.user import User, CustomerType
from app.models.order import Order, OrderItem, OrderStatus
from app.models.coupon import Coupon
from app.models.wallet import WalletTransaction, WalletTransactionType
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
    use_wallet: Optional[bool] = False
    coupon_code: Optional[str] = None
    items: List[WebAppCartItem]

@router.get("/webapp", response_class=HTMLResponse)
async def webapp_page(request: Request):
    """Serve the Telegram Mini App SPA"""
    response = templates.TemplateResponse(
        request=request,
        name="webapp.html",
        context={"request": request, "bot_username": "StoreBot"}
    )
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response

@router.get("/api/webapp/bootstrap")
async def webapp_bootstrap(
    telegram_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db)
):
    """Fetch initial data for Telegram Mini App: categories, products, brands, tags, shipping methods, user wallet & role"""
    clean_tg_id = None
    if telegram_id:
        try:
            clean_tg_id = int(str(telegram_id).strip())
        except (ValueError, TypeError):
            clean_tg_id = None
    # Categories
    cat_res = await db.execute(select(Category).where(Category.is_active.is_(True)).order_by(Category.name))
    categories = [
        {"id": c.id, "name": c.name, "description": c.description}
        for c in cat_res.scalars().all()
    ]

    # Products with variations and wholesale info
    prod_res = await db.execute(
        select(Product)
        .options(selectinload(Product.variations))
        .where(Product.is_active.is_(True))
        .order_by(Product.id.desc())
    )
    raw_products = prod_res.scalars().all()
    products = []
    brands_set = set()
    tags_set = set()

    for p in raw_products:
        if p.brand:
            brands_set.add(p.brand.strip())
        if p.tags:
            for t in p.tags.split(","):
                clean_t = t.strip().lstrip("#")
                if clean_t:
                    tags_set.add(clean_t)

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
                "wholesale_price_usd": v.wholesale_price_usd,
                "wholesale_price_irr": v.wholesale_price_irr,
                "min_wholesale_quantity": v.min_wholesale_quantity,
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
            "wholesale_price_usd": p.wholesale_price_usd,
            "wholesale_price_irr": p.wholesale_price_irr,
            "min_wholesale_quantity": p.min_wholesale_quantity,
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

    # User Profile (Wallet & Wholesale status)
    user_info = {
        "wallet_balance_irr": 0,
        "customer_type": "RETAIL",
        "is_wholesale": False
    }
    if clean_tg_id and clean_tg_id > 0:
        u_res = await db.execute(select(User).where(User.telegram_id == clean_tg_id))
        user_obj = u_res.scalar_one_or_none()
        if user_obj:
            user_info = {
                "wallet_balance_irr": user_obj.wallet_balance_irr or 0,
                "customer_type": user_obj.customer_type or "RETAIL",
                "is_wholesale": (user_obj.customer_type == CustomerType.WHOLESALE.value)
            }

    response = JSONResponse({
        "categories": categories,
        "brands": sorted(list(brands_set)),
        "tags": sorted(list(tags_set)),
        "products": products,
        "shipping_methods": shipping_methods,
        "usd_rate": usd_rate,
        "eur_rate": eur_rate,
        "margin_percent": margin_percent,
        "active_gateways": active_gateways,
        "user": user_info
    })
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response

@router.post("/api/webapp/order")
async def webapp_create_order(
    payload: WebAppOrderCreateRequest,
    db: AsyncSession = Depends(get_db)
):
    """Create order from Telegram Mini App, support wallet payment and coupons"""
    if not payload.items:
        raise HTTPException(status_code=400, detail="سبد خرید خالی است")

    # Validate stock
    cart_tuples = [(it.product_id, it.quantity, it.variation_id) for it in payload.items]
    is_valid, err_msg = await check_cart_stock(db, cart_tuples)
    if not is_valid:
        raise HTTPException(status_code=400, detail=err_msg)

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
            preferred_currency=(payload.currency or "IRT").upper(),
            customer_type=CustomerType.RETAIL.value,
            wallet_balance_irr=0
        )
        db.add(user)
        await db.flush()
    else:
        user.full_name = payload.customer_name
        user.phone_number = payload.phone
        user.address = payload.address
        user.postal_code = payload.postal_code
        user.preferred_currency = (payload.currency or "IRT").upper()

    is_user_wholesale = (user.customer_type == CustomerType.WHOLESALE.value)

    # Calculate item totals & resolve wholesale pricing
    items_total = 0
    order_has_wholesale = False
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
            
            # Check wholesale condition
            min_q = var_obj.min_wholesale_quantity or 1
            ws_price = var_obj.wholesale_price_irr
            is_item_wholesale = (is_user_wholesale or item.quantity >= min_q) and (ws_price is not None and ws_price > 0)
            unit_price = ws_price if is_item_wholesale else var_obj.current_price_irr
            title = f"{p.title} ({var_obj.title})"
        else:
            min_q = p.min_wholesale_quantity or 1
            ws_price = p.wholesale_price_irr
            is_item_wholesale = (is_user_wholesale or item.quantity >= min_q) and (ws_price is not None and ws_price > 0)
            unit_price = ws_price if is_item_wholesale else p.current_price_irr
            title = p.title

        if is_item_wholesale:
            order_has_wholesale = True

        subtotal = unit_price * item.quantity
        items_total += subtotal
        resolved_items.append({
            "product": p,
            "variation": var_obj,
            "title": title,
            "quantity": item.quantity,
            "unit_price": unit_price,
            "subtotal": subtotal,
            "is_wholesale": is_item_wholesale
        })

    # Resolve shipping method
    shipping_cost = 0
    shipping_title = "ارسال عادی"
    if payload.shipping_method_id:
        ship_method = await db.get(ShippingMethod, payload.shipping_method_id)
        if ship_method and ship_method.is_active:
            shipping_cost = ship_method.cost_irr
            shipping_title = ship_method.title

    # Apply Coupon if present
    coupon_id = None
    coupon_code = None
    discount_amount = 0
    if payload.coupon_code and payload.coupon_code.strip():
        c_code = payload.coupon_code.strip().upper()
        c_res = await db.execute(select(Coupon).where(Coupon.code == c_code))
        coupon = c_res.scalar_one_or_none()
        if coupon and coupon.is_valid():
            calc_disc = coupon.calculate_discount(items_total)
            if calc_disc > 0:
                discount_amount = calc_disc
                coupon_id = coupon.id
                coupon_code = coupon.code
                coupon.used_count += 1

    total_after_discount = max(0, items_total - discount_amount)
    final_bill_irr = total_after_discount + shipping_cost

    # Wallet payment deduction
    wallet_paid = 0
    if payload.use_wallet and user.wallet_balance_irr > 0:
        wallet_paid = min(user.wallet_balance_irr, final_bill_irr)
        user.wallet_balance_irr -= wallet_paid

    remaining_to_pay_irr = final_bill_irr - wallet_paid
    is_fully_paid_by_wallet = (remaining_to_pay_irr == 0 and wallet_paid > 0)

    currency = (payload.currency or "IRT").upper()
    gateway_type = payload.gateway_type or ("IRANIAN_CARD" if currency == "IRT" else "PAYPAL")

    usd_rate, _, _ = await get_pricing_config(db)
    eur_rate = await get_eur_rate(db)

    if currency == "USD":
        currency_amount = round(remaining_to_pay_irr / (usd_rate or 1.0), 2)
    elif currency == "EUR":
        currency_amount = round(remaining_to_pay_irr / (eur_rate or 1.0), 2)
    else:
        currency_amount = 0.0

    card = None
    if not is_fully_paid_by_wallet:
        card = await get_next_payment_account(db, gateway_type=gateway_type)
        if not card:
            card = await get_next_payment_account(db, gateway_type="IRANIAN_CARD")
            if not card:
                raise HTTPException(status_code=503, detail="در حال حاضر هیچ حساب فعالی جهت واریز وجود ندارد.")

    order_num = f"ORD-{uuid.uuid4().hex[:8].upper()}"
    new_order = Order(
        order_number=order_num,
        user_id=user.id,
        bank_card_id=card.id if card else None,
        currency=currency,
        payment_gateway_type="WALLET" if is_fully_paid_by_wallet else (card.gateway_type if card else "IRANIAN_CARD"),
        payment_account_identifier="کیف پول کاربر" if is_fully_paid_by_wallet else (card.card_number if card else ""),
        total_amount_currency=currency_amount,
        items_total_irr=items_total,
        discount_amount_irr=discount_amount,
        coupon_id=coupon_id,
        coupon_code=coupon_code,
        wallet_paid_amount_irr=wallet_paid,
        shipping_cost_irr=shipping_cost,
        shipping_method_id=payload.shipping_method_id,
        shipping_method_title=shipping_title,
        total_amount_irr=final_bill_irr,
        is_wholesale=order_has_wholesale,
        status=OrderStatus.PENDING_APPROVAL.value if is_fully_paid_by_wallet else OrderStatus.PENDING_PAYMENT.value,
        shipping_full_name=payload.customer_name,
        shipping_phone=payload.phone,
        shipping_address=payload.address,
        shipping_postal_code=payload.postal_code,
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
            description=f"کسر از کیف پول برای سفارش {order_num}"
        )
        db.add(w_tx)

    for item in resolved_items:
        db.add(OrderItem(
            order_id=new_order.id,
            product_id=item["product"].id,
            variation_id=item["variation"].id if item.get("variation") else None,
            variation_title=item["variation"].title if item.get("variation") else None,
            product_title=item["title"],
            quantity=item["quantity"],
            unit_price_irr=item["unit_price"],
            total_price_irr=item["subtotal"],
            is_wholesale_price=item.get("is_wholesale", False)
        ))

    await db.commit()

    if is_fully_paid_by_wallet:
        try:
            await send_new_order_alert(bot, db, new_order.id)
        except Exception as e:
            logger.warning(f"Could not send new order alert for wallet order: {e}")

        return JSONResponse({
            "success": True,
            "paid_by_wallet": True,
            "order_id": new_order.id,
            "order_number": new_order.order_number,
            "items_total": items_total,
            "discount_amount": discount_amount,
            "wallet_paid": wallet_paid,
            "shipping_cost": shipping_cost,
            "final_total": final_bill_irr,
            "message": "سفارش شما با موفقیت از محل کیف پول پرداخت گردید و ثبت شد."
        })

    return JSONResponse({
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
