import os
import uuid
import logging
from datetime import datetime, timezone
from aiogram import Router, F
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.config import settings
from app.database import get_session_context
from app.models.user import User, CustomerType
from app.models.order import Order, OrderItem, OrderStatus, infer_delivery_type_from_title
from app.models.product import Product
from app.models.shipping import ShippingMethod
from app.models.wallet import WalletTransaction, WalletTransactionType
from app.models.coupon import Coupon
from app.bot.states import CheckoutStates
from app.bot.handlers.cart import get_cart_details
from app.bot.keyboards.inline import get_shipping_methods_keyboard, get_international_gateways_keyboard
from app.services.round_robin import get_next_payment_account
from app.services.currency import get_pricing_config, get_eur_rate, DEFAULT_EUR_USD_RATE
from app.services.inventory import check_cart_stock
from app.services.reporting import send_new_order_alert, send_receipt_for_approval
from app.services.crypto_gateway import CryptoGatewayService

logger = logging.getLogger("store_bot.checkout")
router = Router(name="checkout_router")

@router.callback_query(F.data == "start_checkout")
async def cb_start_checkout(query: CallbackQuery, state: FSMContext):
    """Initiate checkout flow"""
    data = await state.get_data()
    cart = data.get("cart", {})
    items, total_amount = await get_cart_details(cart, user_telegram_id=query.from_user.id)

    if not items or total_amount <= 0:
        await query.answer("Your cart is currently empty!", show_alert=True)
        return

    # Validate stock
    async with get_session_context() as session:
        cart_tuples = [(it["product_id"], it["quantity"], it.get("variation_id")) for it in items]
        is_valid, err_msg = await check_cart_stock(session, cart_tuples)
        if not is_valid:
            await query.answer(err_msg, show_alert=True)
            return

        # Check existing user details
        user_res = await session.execute(select(User).where(User.telegram_id == query.from_user.id))
        user = user_res.scalar_one_or_none()

    await state.set_state(CheckoutStates.waiting_for_name)
    default_name = user.full_name if user and user.full_name else (query.from_user.full_name or "")

    prompt = (
        "📝 <b>Step 1 of 4: Recipient Full Name</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "Please enter the recipient's <b>full name</b> for shipping:"
    )
    if default_name:
        prompt += f"\n<i>(Default: {default_name} — reply with this name or enter a new one)</i>"

    await query.message.answer(prompt, parse_mode="HTML")
    await query.answer()

from app.bot.keyboards.reply import get_main_reply_keyboard

MAIN_MENU_ESCAPE_TEXTS = {
    "📱 Online Store (Mini App)", "🛍 Product Catalog", "🔍 Search Products",
    "🛒 Cart", "📦 Track Orders", "💰 My Wallet", "👥 Referrals & Rewards",
    "💱 Currency (USD / EUR)", "📞 Support & Contact", "👑 Admin Dashboard",
    "cancel", "exit", "back", "stop",
    "📊 Real-Time Sales Stats", "⏳ Pending Orders & Payments", "💾 Download Database Backup",
    "💵 Exchange Rates & FX", "⚠️ Low Inventory Alerts", "🛍 View Customer Storefront", "🆔 My Telegram ID (/myid)"
}

async def check_escape_checkout(message: Message, state: FSMContext) -> bool:
    text = (message.text or "").strip()
    if text.startswith("/") or text in MAIN_MENU_ESCAPE_TEXTS or text.lower() in ["cancel", "exit", "stop", "back"]:
        await state.set_state(None)
        await message.answer(
            "❌ <b>Checkout cancelled.</b> Returned to main menu.",
            reply_markup=get_main_reply_keyboard(),
            parse_mode="HTML"
        )
        return True
    return False

@router.message(CheckoutStates.waiting_for_name)
async def process_name(message: Message, state: FSMContext):
    if await check_escape_checkout(message, state):
        return
    name = message.text.strip()
    if len(name) < 2:
        await message.answer("Please enter a valid full name:")
        return

    await state.update_data(shipping_name=name)
    await state.set_state(CheckoutStates.waiting_for_phone)
    await message.answer(
        "📞 <b>Step 2 of 4: Contact Phone Number</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "Please enter a reachable <b>phone number</b> (e.g. +1 555 123 4567 or +44...):\n"
        "<i>(Includes country code for delivery tracking)</i>",
        parse_mode="HTML"
    )

@router.message(CheckoutStates.waiting_for_phone)
async def process_phone(message: Message, state: FSMContext):
    if await check_escape_checkout(message, state):
        return
    phone = message.text.strip()
    clean_digits = "".join(filter(str.isdigit, phone))
    if len(clean_digits) < 7:
        await message.answer("Please enter a valid phone number (at least 7 digits):")
        return

    await state.update_data(shipping_phone=phone)
    await state.set_state(CheckoutStates.waiting_for_address)
    await message.answer(
        "📍 <b>Step 3 of 4: Delivery Address</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "Please enter your complete shipping address (Street, Apt/Suite, City, State/Province, Country):",
        parse_mode="HTML"
    )

@router.message(CheckoutStates.waiting_for_address)
async def process_address(message: Message, state: FSMContext):
    if await check_escape_checkout(message, state):
        return
    addr = message.text.strip()
    if len(addr) < 5:
        await message.answer("Please enter a more detailed shipping address:")
        return

    await state.update_data(shipping_address=addr)
    await state.set_state(CheckoutStates.waiting_for_postal_code)
    await message.answer(
        "📮 <b>Step 4 of 4: Postal / ZIP Code</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "Please enter your <b>Postal / ZIP Code</b> (or enter 0 if not applicable):",
        parse_mode="HTML"
    )

@router.message(CheckoutStates.waiting_for_postal_code)
async def process_postal_code(message: Message, state: FSMContext):
    if await check_escape_checkout(message, state):
        return
    postal_code = message.text.strip()
    await state.update_data(shipping_postal_code=postal_code)

    # Fetch active shipping methods
    async with get_session_context() as session:
        res = await session.execute(
            select(ShippingMethod)
            .where(ShippingMethod.is_active.is_(True))
            .order_by(ShippingMethod.sort_order, ShippingMethod.id)
        )
        shipping_methods = res.scalars().all()

    if shipping_methods:
        await state.set_state(CheckoutStates.waiting_for_shipping_method)
        kb = get_shipping_methods_keyboard(shipping_methods)
        await message.answer(
            "🚚 <b>Select Delivery Method</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "Please choose your preferred shipping option:",
            reply_markup=kb,
            parse_mode="HTML"
        )
        return

    # Fallback if no shipping method defined: use standard shipping
    data = await state.get_data()
    cart = data.get("cart", {})
    items, items_total = await get_cart_details(cart, user_telegram_id=message.from_user.id)
    if not items:
        await message.answer("Your cart is empty. Please return to the menu.")
        await state.clear()
        return

    await state.update_data(
        shipping_method_id=None,
        shipping_method_title="Standard Worldwide Delivery",
        shipping_cost=0,
        items_total=items_total,
        final_total=items_total
    )
    await state.set_state(CheckoutStates.waiting_for_payment_gateway)
    kb = get_international_gateways_keyboard()
    await message.answer(
        "🌐 <b>Select Payment Method</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"💰 Total Amount: <b>${items_total / 100.0:,.2f} USD</b>\n\n"
        "Please choose your preferred payment option:",
        reply_markup=kb,
        parse_mode="HTML"
    )

@router.callback_query(CheckoutStates.waiting_for_shipping_method, F.data.startswith("ship_method:"))
async def process_shipping_method_choice(query: CallbackQuery, state: FSMContext):
    """Handle shipping method selection callback"""
    method_id = int(query.data.split(":")[1])

    async with get_session_context() as session:
        method = await session.get(ShippingMethod, method_id)
        if not method:
            await query.answer("Shipping method not found.", show_alert=True)
            return

        u_res = await session.execute(select(User).where(User.telegram_id == query.from_user.id))
        user = u_res.scalar_one_or_none()
        currency = user.preferred_currency if user and user.preferred_currency in ["USD", "EUR"] else "USD"
        eur_rate = await get_eur_rate(session)
        wallet_balance = (user.wallet_balance_irr or 0) if user else 0

    data = await state.get_data()
    cart = data.get("cart", {})
    items, items_total = await get_cart_details(cart, user_telegram_id=query.from_user.id)
    shipping_cost = method.cost_irr
    discount = data.get("discount_amount", 0)
    final_total = max(0, items_total - discount) + shipping_cost

    await state.update_data(
        shipping_method_id=method.id,
        shipping_method_title=method.title,
        shipping_cost=shipping_cost,
        items_total=items_total,
        final_total=final_total,
        currency=currency
    )

    deliv_type = infer_delivery_type_from_title(method.title)
    if deliv_type == "COURIER":
        await state.set_state(CheckoutStates.waiting_for_location)
        from aiogram.types import ReplyKeyboardMarkup, KeyboardButton
        loc_kb = ReplyKeyboardMarkup(
            keyboard=[
                [KeyboardButton(text="📍 Send Location / ارسال لوکیشن", request_location=True)],
                [KeyboardButton(text="⏭ Skip / رد کردن")],
            ],
            resize_keyboard=True,
            one_time_keyboard=True,
        )
        msg_text = (
            "📍 <b>Delivery Location (Courier Service)</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "Your selected shipping method is <b>Courier Delivery</b>.\n"
            "To help the courier driver deliver faster and without navigation issues, please share your location:\n\n"
            "▫️ Tap «📍 Send Location» below.\n"
            "▫️ Or send a map link (Google Maps, Neshan, Balad, etc.).\n"
            "▫️ Or tap «⏭ Skip» to use your written street address."
        )
        await query.message.answer(msg_text, reply_markup=loc_kb)
        await query.answer()
        return

    # Non-courier -> continue directly to payment
    await continue_to_payment(query.message, state, query.from_user.id)
    await query.answer()


@router.message(CheckoutStates.waiting_for_location)
async def process_courier_location(message: Message, state: FSMContext):
    """Handle location message (GPS or text link) for courier delivery"""
    from aiogram.types import ReplyKeyboardRemove
    lat = None
    lng = None
    loc_url = None

    if message.location:
        lat = message.location.latitude
        lng = message.location.longitude
        loc_url = f"https://www.google.com/maps?q={lat},{lng}"
    elif message.text:
        txt = message.text.strip()
        if "Skip" not in txt and "رد کردن" not in txt:
            import re
            coord_match = re.search(r"(-?\d+\.\d+)\s*,\s*(-?\d+\.\d+)", txt)
            if coord_match:
                try:
                    lat = float(coord_match.group(1))
                    lng = float(coord_match.group(2))
                    loc_url = f"https://www.google.com/maps?q={lat},{lng}"
                except ValueError:
                    loc_url = txt
            else:
                loc_url = txt

    if lat is not None or lng is not None or loc_url is not None:
        await state.update_data(
            shipping_latitude=lat,
            shipping_longitude=lng,
            shipping_location_url=loc_url,
        )
        ack = "📍 <b>Delivery location recorded successfully.</b>"
    else:
        ack = "👌 <b>Order will be dispatched based on your written address.</b>"

    await message.answer(ack, reply_markup=ReplyKeyboardRemove())
    await continue_to_payment(message, state, message.from_user.id)


async def continue_to_payment(target_message: Message, state: FSMContext, user_tg_id: int):
    """Proceeds to order summary and payment gateway selection"""
    data = await state.get_data()
    cart = data.get("cart", {})
    items, items_total = await get_cart_details(cart, user_telegram_id=user_tg_id)
    shipping_cost = data.get("shipping_cost", 0)
    discount = data.get("discount_amount", 0)
    final_total = data.get("final_total", max(0, items_total - discount) + shipping_cost)
    currency = data.get("currency", "USD")
    method_title = data.get("shipping_method_title", "Standard Delivery")

    async with get_session_context() as session:
        u_res = await session.execute(select(User).where(User.telegram_id == user_tg_id))
        user = u_res.scalar_one_or_none()
        eur_rate = await get_eur_rate(session)
        wallet_balance = (user.wallet_balance_irr or 0) if user else 0

    items_usd = items_total / 100.0
    ship_usd = shipping_cost / 100.0
    total_usd = final_total / 100.0
    total_eur = total_usd * (eur_rate or DEFAULT_EUR_USD_RATE)

    await state.set_state(CheckoutStates.waiting_for_payment_gateway)

    msg = (
        "🌐 <b>Order Summary & Payment Gateway</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"🛍 <b>Items Subtotal:</b> ${items_usd:,.2f} USD\n"
        f"🚚 <b>Shipping ({method_title}):</b> ${ship_usd:,.2f} USD\n"
    )
    if discount > 0:
        msg += f"🎟 <b>Discount:</b> -${discount / 100.0:,.2f} USD\n"

    if currency == "EUR":
        msg += (
            f"💰 <b>Total Payable:</b> <b>€{total_eur:,.2f} EUR</b> (${total_usd:,.2f} USD)\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "Please choose your preferred international payment method:"
        )
    else:
        msg += (
            f"💰 <b>Total Payable:</b> <b>${total_usd:,.2f} USD</b> (approx. €{total_eur:,.2f} EUR)\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "Please choose your preferred international payment method:"
        )

    kb = get_international_gateways_keyboard()
    # Add wallet and coupon buttons
    extra_rows = []
    if wallet_balance > 0:
        bal_usd = wallet_balance / 100.0
        extra_rows.append([InlineKeyboardButton(text=f"💰 Pay with Wallet (${bal_usd:,.2f})", callback_data="checkout_pay_wallet")])
    if discount <= 0:
        extra_rows.append([InlineKeyboardButton(text="🎟 Apply Promo / Coupon Code", callback_data="checkout_apply_coupon")])

    inline_kb = list(kb.inline_keyboard) + extra_rows
    await target_message.answer(msg, reply_markup=InlineKeyboardMarkup(inline_keyboard=inline_kb), parse_mode="HTML")

@router.callback_query(F.data == "checkout_apply_coupon")
async def cb_checkout_apply_coupon(query: CallbackQuery, state: FSMContext):
    """Prompt user to enter discount coupon code"""
    await state.set_state(CheckoutStates.waiting_for_coupon_code)
    await query.message.answer("🎟 Please type and send your <b>coupon code</b>:", parse_mode="HTML")
    await query.answer()

@router.message(CheckoutStates.waiting_for_coupon_code)
async def process_coupon_code(message: Message, state: FSMContext):
    if await check_escape_checkout(message, state):
        return
    """Validate discount coupon code and update order totals"""
    code = message.text.strip().upper()
    data = await state.get_data()
    cart = data.get("cart", {})
    items, items_total = await get_cart_details(cart, user_telegram_id=message.from_user.id)
    shipping_cost = data.get("shipping_cost", 0)

    async with get_session_context() as session:
        c_res = await session.execute(select(Coupon).where(Coupon.code == code))
        coupon = c_res.scalar_one_or_none()

        if not coupon:
            await message.answer("❌ Invalid coupon code. Please check and try again, or continue with payment.")
            return

        is_valid, err = coupon.is_valid(items_total)
        if not is_valid:
            await message.answer(f"❌ {err}")
            return

        discount = coupon.calculate_discount(items_total)
        coupon.used_count += 1
        await session.commit()

    total_after_disc = max(0, items_total - discount)
    final_total = total_after_disc + shipping_cost

    await state.update_data(
        coupon_id=coupon.id,
        coupon_code=coupon.code,
        discount_amount=discount,
        final_total=final_total
    )
    await state.set_state(CheckoutStates.waiting_for_payment_gateway)

    disc_usd = discount / 100.0
    tot_usd = final_total / 100.0

    kb = get_international_gateways_keyboard()
    await message.answer(
        f"✅ <b>Coupon «{coupon.code}» applied successfully!</b>\n"
        f"🎁 Discount: <b>-${disc_usd:,.2f} USD</b>\n"
        f"💰 New Grand Total: <b>${tot_usd:,.2f} USD</b>\n\n"
        f"Please select your preferred payment method below:",
        reply_markup=kb,
        parse_mode="HTML"
    )

@router.callback_query(F.data == "checkout_pay_wallet")
async def cb_checkout_pay_wallet(query: CallbackQuery, state: FSMContext):
    """Pay full or partial order from user wallet"""
    data = await state.get_data()
    cart = data.get("cart", {})
    items, items_total = await get_cart_details(cart, user_telegram_id=query.from_user.id)
    if not items:
        await query.answer("Your cart is empty!", show_alert=True)
        return

    final_total = data.get("final_total", items_total)

    async with get_session_context() as session:
        u_res = await session.execute(select(User).where(User.telegram_id == query.from_user.id))
        user = u_res.scalar_one_or_none()
        if not user or (user.wallet_balance_irr or 0) <= 0:
            await query.answer("Your wallet balance is $0.00.", show_alert=True)
            return

        wallet_balance = user.wallet_balance_irr or 0

        # Full payment scenario
        if wallet_balance >= final_total:
            user.wallet_balance_irr -= final_total
            order_num = f"ORD-{datetime.now(timezone.utc).replace(tzinfo=None).strftime('%y%m%d')}-{uuid.uuid4().hex[:6].upper()}"

            new_order = Order(
                order_number=order_num,
                user_id=user.id,
                currency="USD",
                payment_gateway_type="WALLET",
                payment_account_identifier="User Wallet Balance",
                total_amount_currency=final_total / 100.0,
                total_amount_irr=final_total,
                items_total_irr=items_total,
                discount_amount_irr=data.get("discount_amount", 0),
                coupon_id=data.get("coupon_id"),
                coupon_code=data.get("coupon_code"),
                wallet_paid_amount_irr=final_total,
                shipping_cost_irr=data.get("shipping_cost", 0),
                shipping_method_id=data.get("shipping_method_id"),
                shipping_method_title=data.get("shipping_method_title"),
                delivery_type=infer_delivery_type_from_title(data.get("shipping_method_title", "")),
                status=OrderStatus.PROCESSING.value,
                is_wholesale=any(it.get("is_wholesale") for it in items),
                shipping_full_name=data.get("shipping_name") or user.full_name,
                shipping_phone=data.get("shipping_phone") or user.phone_number,
                shipping_address=data.get("shipping_address") or user.address,
                shipping_postal_code=data.get("shipping_postal_code") or user.postal_code,
                shipping_latitude=data.get("shipping_latitude"),
                shipping_longitude=data.get("shipping_longitude"),
                shipping_location_url=data.get("shipping_location_url"),
            )
            session.add(new_order)
            await session.flush()

            w_tx = WalletTransaction(
                user_id=user.id,
                amount_irr=-final_total,
                balance_after_irr=user.wallet_balance_irr,
                tx_type=WalletTransactionType.ORDER_PAYMENT.value,
                order_id=new_order.id,
                description=f"Order {order_num} payment via wallet"
            )
            session.add(w_tx)

            for it in items:
                session.add(OrderItem(
                    order_id=new_order.id,
                    product_id=it["product_id"],
                    variation_id=it.get("variation_id"),
                    variation_title=it.get("variation_title"),
                    product_title=it["title"],
                    quantity=it["quantity"],
                    unit_price_irr=it["unit_price"],
                    total_price_irr=it["total_price"],
                    is_wholesale_price=it.get("is_wholesale", False)
                ))

            await session.commit()
            order_id = new_order.id

            try:
                await send_new_order_alert(query.bot, session, order_id)
            except Exception as e:
                logger.warning(f"Failed to alert supergroup: {e}")

            await state.clear()
            success_msg = (
                f"🎉 <b>Order Placed & Paid Successfully!</b>\n"
                f"━━━━━━━━━━━━━━━━━━━\n"
                f"🔖 <b>Order Number:</b> <code>{order_num}</code>\n"
                f"💰 <b>Paid via Wallet:</b> ${final_total / 100.0:,.2f} USD\n"
                f"💳 <b>Remaining Balance:</b> ${user.wallet_balance_irr / 100.0:,.2f} USD\n\n"
                f"✅ Your order is confirmed and routed for fulfillment."
            )
            await query.message.answer(success_msg, parse_mode="HTML")
            await query.answer()
            return

        # Partial payment scenario
        wallet_deduct = wallet_balance
        user.wallet_balance_irr = 0
        remaining_to_pay = final_total - wallet_deduct

        w_tx = WalletTransaction(
            user_id=user.id,
            amount_irr=-wallet_deduct,
            balance_after_irr=0,
            tx_type=WalletTransactionType.ORDER_PAYMENT.value,
            description="Partial order payment via wallet"
        )
        session.add(w_tx)
        await session.commit()

        await state.update_data(
            wallet_paid_amount=wallet_deduct,
            final_total=remaining_to_pay
        )

        deduct_usd = wallet_deduct / 100.0
        rem_usd = remaining_to_pay / 100.0
        await query.answer(f"${deduct_usd:,.2f} applied from wallet.", show_alert=True)
        await query.message.answer(
            f"💰 <b>Applied from Wallet:</b> <b>${deduct_usd:,.2f} USD</b>\n"
            f"Remaining balance to pay: <b>${rem_usd:,.2f} USD</b>\n\n"
            f"Please choose your payment method for the remainder:",
            reply_markup=get_international_gateways_keyboard(),
            parse_mode="HTML"
        )

@router.callback_query(CheckoutStates.waiting_for_payment_gateway, F.data.startswith("gw_choice:"))
async def process_international_gateway_choice(query: CallbackQuery, state: FSMContext):
    """Handle customer selection of payment gateway (STRIPE, PAYPAL, CRYPTO, WIRE_TRANSFER)"""
    gateway_type = query.data.split(":")[1]
    data = await state.get_data()
    cart = data.get("cart", {})
    items, items_total = await get_cart_details(cart, user_telegram_id=query.from_user.id)

    if not items:
        await query.answer("Your cart is empty!", show_alert=True)
        await state.clear()
        return

    final_total = data.get("final_total", items_total)
    total_usd = final_total / 100.0

    async with get_session_context() as session:
        if gateway_type in ["CRYPTO", "CRYPTO_WALLET"]:
            account = await get_next_payment_account(session, gateway_type="CRYPTO_WALLET") or await get_next_payment_account(session, gateway_type="CRYPTO")
        else:
            account = await get_next_payment_account(session, gateway_type=gateway_type)
        eur_rate = await get_eur_rate(session)

        # Get or create User
        u_res = await session.execute(select(User).where(User.telegram_id == query.from_user.id))
        user = u_res.scalar_one_or_none()
        if not user:
            user = User(
                telegram_id=query.from_user.id,
                username=query.from_user.username,
                full_name=data.get("shipping_name"),
                customer_type=CustomerType.RETAIL.value,
                preferred_currency=data.get("currency", "USD"),
                is_blocked=False,
                wallet_balance_irr=0
            )
            session.add(user)
            await session.flush()

        user.phone_number = data.get("shipping_phone")
        user.address = data.get("shipping_address")
        user.postal_code = data.get("shipping_postal_code")

        order_num = f"ORD-{datetime.now(timezone.utc).replace(tzinfo=None).strftime('%y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        initial_status = OrderStatus.PROCESSING.value if gateway_type in ["STRIPE", "PAYPAL"] else OrderStatus.PENDING_PAYMENT.value

        account_id = account.id if account else None
        account_ident = account.card_number if account else gateway_type

        order = Order(
            order_number=order_num,
            user_id=user.id,
            bank_card_id=account_id,
            currency="USD",
            payment_gateway_type=gateway_type,
            payment_account_identifier=account_ident,
            total_amount_currency=total_usd,
            crypto_amount=total_usd if gateway_type in ["CRYPTO", "CRYPTO_WALLET"] else 0.0,
            total_amount_irr=final_total,
            items_total_irr=items_total,
            discount_amount_irr=data.get("discount_amount", 0),
            coupon_id=data.get("coupon_id"),
            coupon_code=data.get("coupon_code"),
            wallet_paid_amount_irr=data.get("wallet_paid_amount", 0),
            is_wholesale=any(it.get("is_wholesale") for it in items),
            shipping_cost_irr=data.get("shipping_cost", 0),
            shipping_method_id=data.get("shipping_method_id"),
            shipping_method_title=data.get("shipping_method_title"),
            delivery_type=infer_delivery_type_from_title(data.get("shipping_method_title", "")),
            status=initial_status,
            shipping_full_name=data.get("shipping_name"),
            shipping_phone=data.get("shipping_phone"),
            shipping_address=data.get("shipping_address"),
            shipping_postal_code=data.get("shipping_postal_code"),
            shipping_latitude=data.get("shipping_latitude"),
            shipping_longitude=data.get("shipping_longitude"),
            shipping_location_url=data.get("shipping_location_url"),
        )
        session.add(order)
        await session.flush()

        for it in items:
            order_item = OrderItem(
                order_id=order.id,
                product_id=it["product_id"],
                variation_id=it.get("variation_id"),
                variation_title=it.get("variation_title"),
                product_title=it["title"],
                quantity=it["quantity"],
                unit_price_irr=it["unit_price"],
                total_price_irr=it["total_price"],
                is_wholesale_price=it.get("is_wholesale", False)
            )
            session.add(order_item)

        await session.commit()
        order_id = order.id

    # Alert supergroup and admin
    async with get_session_context() as session:
        try:
            await send_new_order_alert(query.bot, session, order_id)
        except Exception as e:
            logger.warning(f"Could not alert supergroup: {e}")

    # Prepare response text
    total_eur = round(total_usd * (eur_rate or DEFAULT_EUR_USD_RATE), 2)
    instr = f"\n📝 <b>Instructions:</b> {account.instructions}" if account and account.instructions else ""

    if gateway_type == "STRIPE":
        checkout_url = f"{settings.clean_webapp_url.rstrip('/')}/store/checkout"
        msg = (
            "💳 <b>Credit / Debit Card Payment (Stripe)</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"🔖 <b>Order Reference:</b> <code>{order_num}</code>\n"
            f"💰 <b>Total Due:</b> <b>${total_usd:,.2f} USD</b> (approx. €{total_eur:,.2f} EUR)\n\n"
            "Your order is reserved! You can complete your secure checkout instantly via our online payment gateway.\n"
            f"{instr}"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💳 Pay Now Online", url=checkout_url)],
            [InlineKeyboardButton(text="📦 Track My Orders", callback_data="my_orders")]
        ])
    elif gateway_type == "PAYPAL":
        paypal_id = account.card_number if account else "payments@globalstore.com"
        msg = (
            "🅿️ <b>PayPal Express Payment</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"🔖 <b>Order Reference:</b> <code>{order_num}</code>\n"
            f"💰 <b>Total Due:</b> <b>${total_usd:,.2f} USD</b> (approx. €{total_eur:,.2f} EUR)\n\n"
            f"👤 <b>Account Name:</b> {account.cardholder_name if account else 'Global Store Corp'}\n"
            f"📧 <b>PayPal Account:</b>\n<code>{paypal_id}</code>\n"
            f"<i>(Tap email to copy)</i>\n"
            f"{instr}\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "📸 <b>Next Step:</b> Please send the amount to the PayPal address above. You can optionally reply here with your transaction ID or payment confirmation screenshot."
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📦 View Order Status", callback_data="my_orders")]
        ])
    elif gateway_type in ["CRYPTO", "CRYPTO_WALLET"]:
        auto_inv = None
        if CryptoGatewayService.is_automated_gateway_enabled():
            auto_inv = await CryptoGatewayService.create_invoice(
                order_number=order_num,
                amount=total_usd,
                currency="USD",
                description=f"Bot Order {order_num}"
            )
            if auto_inv.get("success"):
                async with get_session_context() as session:
                    o_db = await session.get(Order, order_id)
                    if o_db:
                        o_db.crypto_txid = auto_inv.get("track_id")
                        o_db.crypto_amount = total_usd
                        await session.commit()

        if auto_inv and auto_inv.get("pay_url"):
            msg = (
                "⚡ <b>Automated Crypto Gateway Payment</b>\n"
                "━━━━━━━━━━━━━━━━━━━\n"
                f"🔖 <b>Order Reference:</b> <code>{order_num}</code>\n"
                f"💰 <b>Total Due:</b> <b>${total_usd:,.2f} USD</b>\n"
                f"🌐 <b>Gateway:</b> {auto_inv.get('provider', 'Crypto Gateway')}\n\n"
                "Tap the button below to complete payment securely with USDT, BTC, ETH, TON, etc.\n"
                "Your order will be approved automatically upon blockchain confirmation!\n"
                "━━━━━━━━━━━━━━━━━━━\n"
                "<i>(Or send your TXID / receipt screenshot here)</i>"
            )
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="⚡ Pay with Crypto Now", url=auto_inv["pay_url"])],
                [InlineKeyboardButton(text="📦 View Order Status", callback_data="my_orders")]
            ])
        else:
            crypto_addr = account.card_number if account else "TRC20_USDT_DEFAULT_ADDRESS"
            memo_row = f"\n🔹 <b>Memo / Tag:</b> <code>{account.iban}</code>" if account and account.iban else ""
            msg = (
                "🪙 <b>Cryptocurrency Payment (USDT TRC20 / ERC20)</b>\n"
                "━━━━━━━━━━━━━━━━━━━\n"
                f"🔖 <b>Order Reference:</b> <code>{order_num}</code>\n"
                f"💰 <b>Amount:</b> <b>{total_usd:,.2f} USDT</b>\n\n"
                f"🪙 <b>Network:</b> {account.bank_name if account else 'TRC20 (Tron)'}\n"
                f"📍 <b>Deposit Wallet Address:</b>\n"
                f"<code>{crypto_addr}</code>{memo_row}\n"
                f"<i>(Tap to copy wallet address)</i>\n"
                f"{instr}\n"
                "━━━━━━━━━━━━━━━━━━━\n"
                "📸 <b>Next Step:</b> Transfer the exact USDT amount, then reply with your Transaction Hash (TxHash) or screenshot to confirm."
            )
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="📦 View Order Status", callback_data="my_orders")]
            ])
    else:  # WIRE_TRANSFER / SEPA
        bank_name = account.bank_name if account else "International Wire / SEPA"
        holder = account.cardholder_name if account else "Global Store LLC"
        iban = account.iban or (account.card_number if account else "DE89370400440532013000")
        msg = (
            "🏦 <b>SEPA / International Wire Transfer</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"🔖 <b>Order Reference:</b> <code>{order_num}</code>\n"
            f"💰 <b>Amount:</b> <b>€{total_eur:,.2f} EUR</b> (${total_usd:,.2f} USD)\n\n"
            f"🏦 <b>Bank Name:</b> {bank_name}\n"
            f"👤 <b>Account Holder:</b> {holder}\n"
            f"🏛 <b>IBAN:</b>\n<code>{iban}</code>\n"
            f"🔹 <b>Reference / Note:</b> <code>{order_num}</code>\n"
            f"{instr}\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "📸 <b>Next Step:</b> Complete the transfer with your order reference, then upload your wire transfer receipt here."
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📦 View Order Status", callback_data="my_orders")]
        ])

    # Save order_id in state in case they send a receipt photo
    await state.update_data(order_id=order_id, order_number=order_num, cart={})
    await state.set_state(CheckoutStates.waiting_for_receipt_photo)

    await query.message.answer(msg, reply_markup=kb, parse_mode="HTML")
    await query.answer()

@router.message(CheckoutStates.waiting_for_receipt_photo, F.photo | F.document)
async def process_receipt_upload(message: Message, state: FSMContext):
    """Receive and save the payment receipt photo"""
    data = await state.get_data()
    existing_order_id = data.get("order_id")

    if not existing_order_id:
        await message.answer("No active order awaiting payment proof. Please start from the main menu.")
        await state.clear()
        return

    if message.photo:
        photo_obj = message.photo[-1]
        file_id = photo_obj.file_id
    elif message.document and message.document.mime_type and message.document.mime_type.startswith("image/"):
        file_id = message.document.file_id
    else:
        await message.answer("Please send your payment proof as an image.")
        return

    async with get_session_context() as session:
        o_res = await session.execute(
            select(Order).options(selectinload(Order.user)).where(Order.id == existing_order_id)
        )
        order = o_res.scalar_one_or_none()
        if not order:
            await message.answer("Order not found or expired.")
            await state.clear()
            return

        file_info = await message.bot.get_file(file_id)
        ext = os.path.splitext(file_info.file_path or ".jpg")[1]
        local_filename = f"{order.order_number}{ext}"
        local_path = str(settings.UPLOAD_DIR / "receipts" / local_filename)

        try:
            await message.bot.download_file(file_info.file_path, destination=local_path)
        except Exception as e:
            logger.error(f"Failed to download receipt file: {e}")
            local_path = None

        order.receipt_image_url = local_path
        order.receipt_telegram_file_id = file_id
        order.status = OrderStatus.PENDING_APPROVAL.value
        await session.commit()
        order_id = order.id
        order_num = order.order_number
        order_total_usd = float(order.total_amount_irr or 0) / 100.0
        cust_name = order.shipping_full_name or (order.user.full_name if order.user else "Customer")

    # Post notifications
    async with get_session_context() as session:
        await send_receipt_for_approval(message.bot, session, order_id)

    for admin_id in settings.admin_ids:
        if admin_id:
            try:
                await message.bot.send_message(
                    chat_id=admin_id,
                    text=(
                        f"🔔 <b>Payment proof uploaded for order!</b>\n"
                        f"Order Number: <code>{order_num}</code>\n"
                        f"Total: ${order_total_usd:,.2f} USD\n"
                        f"Customer: {cust_name}\n"
                        f"Please review in the Receipts topic or Admin panel."
                    ),
                    parse_mode="HTML"
                )
            except Exception as e:
                logger.warning(f"Could not notify admin {admin_id}: {e}")

    await state.clear()
    await message.answer(
        f"🎉 <b>Payment confirmation received for order <code>{order_num}</code>!</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "Your receipt has been submitted for verification.\n"
        "Once verified, your order will be prepared for immediate dispatch.\n\n"
        "Thank you for your order! ✨",
        parse_mode="HTML"
    )

@router.message(CheckoutStates.waiting_for_receipt_photo, F.text)
async def process_receipt_text_txid(message: Message, state: FSMContext):
    """Handle text message as Transaction ID (TXID) / blockchain hash"""
    if await check_escape_checkout(message, state):
        return
    txid_text = message.text.strip()
    if len(txid_text) < 8:
        await message.answer("Please send a valid Transaction Hash (TXID) or photo of your receipt (or send /cancel to return to main menu):")
        return

    data = await state.get_data()
    existing_order_id = data.get("order_id")
    if not existing_order_id:
        await message.answer("No active order awaiting payment proof. Please start from the main menu.")
        await state.clear()
        return

    async with get_session_context() as session:
        o_res = await session.execute(
            select(Order).options(selectinload(Order.user)).where(Order.id == existing_order_id)
        )
        order = o_res.scalar_one_or_none()
        if not order:
            await message.answer("Order not found or expired.")
            await state.clear()
            return

        order.crypto_txid = txid_text
        order.status = OrderStatus.PENDING_APPROVAL.value
        await session.commit()
        order_id = order.id
        order_num = order.order_number
        order_total_usd = order.total_amount_currency or (order.total_amount_irr / 100.0)
        cust_name = order.shipping_full_name or (order.user.full_name if order.user else "Customer")

    # Post notifications
    async with get_session_context() as session:
        await send_receipt_for_approval(message.bot, session, order_id)

    for admin_id in settings.admin_ids:
        if admin_id:
            try:
                await message.bot.send_message(
                    chat_id=admin_id,
                    text=(
                        f"🔔 <b>Blockchain TXID submitted for order!</b>\n"
                        f"Order: <code>{order_num}</code>\n"
                        f"TXID: <code>{txid_text}</code>\n"
                        f"Total: ${order_total_usd:,.2f} USD\n"
                        f"Customer: {cust_name}\n"
                        f"Please verify in the Receipts topic or Admin panel."
                    ),
                    parse_mode="HTML"
                )
            except Exception as e:
                logger.warning(f"Could not notify admin {admin_id}: {e}")

    await state.clear()
    await message.answer(
        f"🎉 <b>Transaction Hash recorded for order <code>{order_num}</code>!</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"🔗 <b>TXID:</b> <code>{txid_text}</code>\n"
        "Your payment is being verified by our team.\n\n"
        "Thank you for your order! ✨",
        parse_mode="HTML"
    )

@router.message(CheckoutStates.waiting_for_receipt_photo)
async def invalid_receipt_message(message: Message):
    await message.answer(
        "ℹ️ If you have completed your payment, please send an image, screenshot, or blockchain TXID.\n"
        "You can type /start at any time to return to the main menu."
    )
