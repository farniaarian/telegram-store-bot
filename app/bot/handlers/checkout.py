import os
import uuid
import logging
from datetime import datetime, timezone
from aiogram import Router, F
from aiogram.types import (
    CallbackQuery,
    Message,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from aiogram.fsm.context import FSMContext
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.config import settings
from app.database import get_session_context
from app.models.user import User, CustomerType
from app.models.shipping import ShippingMethod
from app.models.order import (
    Order,
    OrderItem,
    OrderStatus,
    infer_delivery_type_from_title,
)
from app.models.wallet import WalletTransaction, WalletTransactionType
from app.models.coupon import Coupon
from app.bot.states import CheckoutStates
from app.bot.handlers.cart import get_cart_details
from app.bot.keyboards.inline import (
    get_shipping_methods_keyboard,
    get_international_gateways_keyboard,
)
from app.services.round_robin import get_next_bank_card, get_next_payment_account
from app.services.currency import get_pricing_config, get_eur_rate
from app.services.inventory import check_cart_stock
from app.services.reporting import send_new_order_alert, send_receipt_for_approval
from app.services.crypto_gateway import CryptoGatewayService
from app.services.checkout_service import process_full_wallet_payment

logger = logging.getLogger("store_bot.checkout")
router = Router(name="checkout_router")


@router.callback_query(F.data == "start_checkout")
async def cb_start_checkout(query: CallbackQuery, state: FSMContext):
    """Initiate checkout flow"""
    data = await state.get_data()
    cart = data.get("cart", {})
    items, total_amount = await get_cart_details(cart)

    if not items or total_amount <= 0:
        await query.answer("سبد خرید شما خالی است!", show_alert=True)
        return

    # Validate stock
    async with get_session_context() as session:
        cart_tuples = [
            (it["product_id"], it["quantity"], it.get("variation_id")) for it in items
        ]
        is_valid, err_msg = await check_cart_stock(session, cart_tuples)
        if not is_valid:
            await query.answer(err_msg, show_alert=True)
            return

        # Check existing user details
        user_res = await session.execute(
            select(User).where(User.telegram_id == query.from_user.id)
        )
        user = user_res.scalar_one_or_none()

    await state.set_state(CheckoutStates.waiting_for_name)
    default_name = (
        user.full_name if user and user.full_name else (query.from_user.full_name or "")
    )

    prompt = (
        "📝 <b>مرحله ۱ از ۴: مشخصات تحویل‌گیرنده</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "لطفاً <b>نام و نام خانوادگی کامل</b> تحویل‌گیرنده سفارش را ارسال فرمایید:"
    )
    if default_name:
        prompt += f"\n<i>(پیش‌فرض: {default_name} - برای تایید همین نام را بفرستید یا نام جدید بنویسید)</i>"

    await query.message.answer(prompt)
    await query.answer()


@router.message(CheckoutStates.waiting_for_name)
async def process_name(message: Message, state: FSMContext):
    name = message.text.strip()
    if len(name) < 3:
        await message.answer("لطفاً یک نام و نام خانوادگی معتبر وارد نمایید:")
        return

    await state.update_data(shipping_name=name)
    await state.set_state(CheckoutStates.waiting_for_phone)
    await message.answer(
        "📞 <b>مرحله ۲ از ۴: شماره تماس</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "لطفاً <b>شماره موبایل</b> در دسترس تحویل‌گیرنده (جهت هماهنگی ارسال) را وارد کنید:\n"
        "<i>(مثال: 09123456789)</i>"
    )


@router.message(CheckoutStates.waiting_for_phone)
async def process_phone(message: Message, state: FSMContext):
    phone = message.text.strip()
    clean_digits = "".join(filter(str.isdigit, phone))
    if len(clean_digits) < 10:
        await message.answer(
            "شماره موبایل وارد شده نامعتبر است. لطفاً مجدداً شماره صحیح را بفرستید:"
        )
        return

    await state.update_data(shipping_phone=phone)
    await state.set_state(CheckoutStates.waiting_for_address)
    await message.answer(
        "📍 <b>مرحله ۳ از ۴: آدرس دقیق پستی</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "لطفاً استان، شهر، خیابان، کوچه، پلاک و واحد خود را به طور کامل بنویسید:"
    )


@router.message(CheckoutStates.waiting_for_address)
async def process_address(message: Message, state: FSMContext):
    addr = message.text.strip()
    if len(addr) < 8:
        await message.answer("لطفاً آدرس پستی را با جزییات کامل‌تری وارد نمایید:")
        return

    await state.update_data(shipping_address=addr)
    await state.set_state(CheckoutStates.waiting_for_postal_code)
    await message.answer(
        "📮 <b>مرحله ۴ از ۴: کد پستی ده‌رقمی</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "لطفاً <b>کد پستی ۱۰ رقمی</b> مقصد را وارد نمایید (در صورت نداشتن، عدد 0 را بفرستید):"
    )


@router.message(CheckoutStates.waiting_for_postal_code)
async def process_postal_code(message: Message, state: FSMContext):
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
            "🚚 <b>مرحله ۵ از ۵: روش ارسال سفارش</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "لطفاً نحوه ارسال مرسوله خود را انتخاب فرمایید:",
            reply_markup=kb,
        )
        return

    # Fallback if no shipping methods defined
    data = await state.get_data()
    cart = data.get("cart", {})
    items, items_total = await get_cart_details(cart)
    if not items:
        await message.answer("سبد خرید شما خالی است. لطفاً از منو دوباره شروع کنید.")
        await state.clear()
        return

    async with get_session_context() as session:
        card = await get_next_bank_card(session)
        if not card:
            await message.answer(
                "⚠️ هیچ کارت بانکی فعالی در سیستم موجود نیست. به پشتیبانی پیام دهید."
            )
            await state.clear()
            return

    await state.update_data(
        shipping_method_id=None,
        shipping_method_title="ارسال استاندارد",
        shipping_cost=0,
        items_total=items_total,
        final_total=items_total,
        assigned_card_id=card.id,
    )
    await state.set_state(CheckoutStates.waiting_for_receipt_photo)

    iban_text = f"\n🔹 شماره شبا: <code>{card.iban}</code>" if card.iban else ""
    payment_instruction = (
        "💳 <b>اطلاعات پرداخت و شماره کارت اختصاصی</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"💰 <b>مبلغ قابل پرداخت:</b> <b>{items_total:,.0f} تومان</b>\n\n"
        f"🏦 <b>بانک:</b> {card.bank_name}\n"
        f"👤 <b>صاحب حساب:</b> {card.cardholder_name}\n"
        f"💳 <b>شماره کارت:</b>\n"
        f"<code>{card.card_number}</code>\n"
        f"<i>(روی شماره کارت ضربه بزنید تا کپی شود)</i>\n"
        f"{iban_text}\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "📸 <b>دستورالعمل نهایی:</b>\n"
        "۱. مبلغ فوق را به شماره کارت بالا واریز کنید.\n"
        "۲. سپس <b>تصویر فیش یا اسکرین‌شات رسید واریزی</b> را همینجا ارسال فرمایید."
    )
    await message.answer(payment_instruction)


@router.callback_query(
    CheckoutStates.waiting_for_shipping_method, F.data.startswith("ship_method:")
)
async def process_shipping_method_choice(query: CallbackQuery, state: FSMContext):
    """Handle shipping method selection callback with multi-currency routing"""
    method_id = int(query.data.split(":")[1])

    async with get_session_context() as session:
        method = await session.get(ShippingMethod, method_id)
        if not method:
            await query.answer("روش ارسال یافت نشد!", show_alert=True)
            return

        u_res = await session.execute(
            select(User).where(User.telegram_id == query.from_user.id)
        )
        user = u_res.scalar_one_or_none()
        currency = user.preferred_currency if user else "IRT"

    data = await state.get_data()
    cart = data.get("cart", {})
    items, items_total = await get_cart_details(cart)
    shipping_cost = method.cost_irr
    final_total = items_total + shipping_cost

    await state.update_data(
        shipping_method_id=method.id,
        shipping_method_title=method.title,
        shipping_cost=shipping_cost,
        items_total=items_total,
        final_total=final_total,
        currency=currency,
    )

    deliv_type = infer_delivery_type_from_title(method.title)
    if deliv_type == "COURIER":
        await state.set_state(CheckoutStates.waiting_for_location)
        from aiogram.types import ReplyKeyboardMarkup, KeyboardButton
        loc_kb = ReplyKeyboardMarkup(
            keyboard=[
                [KeyboardButton(text="📍 ارسال لوکیشن من", request_location=True)],
                [KeyboardButton(text="⏭ رد کردن و استفاده از آدرس متنی")],
            ],
            resize_keyboard=True,
            one_time_keyboard=True,
        )
        msg_text = (
            "📍 <b>مرحله ۵: موقعیت مکانی تحویل (ویژه ارسال با پیک)</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "روش ارسال انتخابی شما <b>پیک موتوری</b> است.\n"
            "جهت تحویل سریع‌تر و بدون تماس اضافه راننده، لطفاً موقعیت مکانی (لوکیشن) خود را ارسال فرمایید:\n\n"
            "▫️ روی دکمه‌ی «📍 ارسال لوکیشن من» زیر ضربه بزنید.\n"
            "▫️ یا لینک لوکیشن (از نشان، بلد یا گوگل‌مپ) را ارسال فرمایید.\n"
            "▫️ یا روی «⏭ رد کردن» بزنید تا بر اساس نشانی متنی ارسال شود."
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
        if "رد کردن" not in txt:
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
        ack = "📍 <b>موقعیت مکانی شما برای ارسال پیک با موفقیت ثبت شد.</b>"
    else:
        ack = "👌 <b>سفارش بر اساس نشانی متنی شما ارسال خواهد شد.</b>"

    await message.answer(ack, reply_markup=ReplyKeyboardRemove())
    await continue_to_payment(message, state, message.from_user.id)


async def continue_to_payment(target_message: Message, state: FSMContext, user_tg_id: int):
    """Proceeds to order generation and bank card/gateway presentation"""
    data = await state.get_data()
    cart = data.get("cart", {})
    items, items_total = await get_cart_details(cart)
    shipping_cost = data.get("shipping_cost", 0)
    final_total = data.get("final_total", items_total + shipping_cost)
    currency = data.get("currency", "IRT")
    method_title = data.get("shipping_method_title", "ارسال استاندارد")
    method_id = data.get("shipping_method_id")

    # If international currency (USD or EUR)
    if currency in ["USD", "EUR"]:
        async with get_session_context() as session:
            usd_rate, _, _ = await get_pricing_config(session)
            eur_rate = await get_eur_rate(session)

        rate = usd_rate if currency == "USD" else eur_rate
        curr_total = round(final_total / (rate or 1.0), 2)
        curr_items = round(items_total / (rate or 1.0), 2)
        curr_ship = round(shipping_cost / (rate or 1.0), 2)
        sym = "$" if currency == "USD" else "€"

        await state.update_data(currency_amount=curr_total, currency=currency)
        await state.set_state(CheckoutStates.waiting_for_payment_gateway)

        msg = (
            "🌐 <b>صورتحساب نهایی و انتخاب درگاه پرداخت بین‌المللی</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"🛍 <b>مجموع کالاها:</b> {sym}{curr_items:,.2f}\n"
            f"🚚 <b>روش ارسال:</b> {method_title} ({sym}{curr_ship:,.2f})\n"
            f"💰 <b>مجموع کل قابل پرداخت:</b> <b>{sym}{curr_total:,.2f} {currency}</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "لطفاً روش پرداخت ارزی خود را انتخاب فرمایید:"
        )
        kb = get_international_gateways_keyboard()
        await target_message.answer(msg, reply_markup=kb)
        return

    # Iranian Toman flow
    async with get_session_context() as session:
        card = await get_next_payment_account(session, gateway_type="IRANIAN_CARD")
        if not card:
            await target_message.answer(
                "⚠️ در حال حاضر هیچ کارت بانکی فعالی در سیستم موجود نیست. لطفاً به پشتیبانی پیام دهید."
            )
            await state.clear()
            return

        u_res = await session.execute(
            select(User).where(User.telegram_id == user_tg_id)
        )
        user = u_res.scalar_one_or_none()
        if not user:
            user = User(
                telegram_id=user_tg_id,
                username=target_message.chat.username if hasattr(target_message, "chat") else None,
                full_name=data.get("shipping_name"),
                customer_type=CustomerType.RETAIL.value,
                preferred_currency="IRT",
                is_blocked=False,
                wallet_balance_irr=0,
            )
            session.add(user)
            await session.flush()

        user.phone_number = data.get("shipping_phone")
        user.address = data.get("shipping_address")
        user.postal_code = data.get("shipping_postal_code")
        wallet_balance = user.wallet_balance_irr or 0

        # Allocate unique payment delta for Bank SMS matching
        delta = 0
        if getattr(settings, "BANK_SMS_AUTO_VERIFY_ENABLED", True):
            from app.services.unique_amount import allocate_unique_payment_delta

            delta = await allocate_unique_payment_delta(session, final_total, card.id)

        final_with_delta = final_total + delta
        order_num = f"ORD-{datetime.now(timezone.utc).replace(tzinfo=None).strftime('%y%m%d')}-{uuid.uuid4().hex[:6].upper()}"

        order = Order(
            order_number=order_num,
            user_id=user.id,
            bank_card_id=card.id,
            currency="IRT",
            payment_gateway_type="IRANIAN_CARD",
            payment_account_identifier=card.card_number,
            total_amount_currency=0.0,
            crypto_amount=0.0,
            total_amount_irr=final_with_delta,
            payment_delta_irr=delta,
            items_total_irr=items_total,
            discount_amount_irr=data.get("discount_amount", 0),
            coupon_id=data.get("coupon_id"),
            coupon_code=data.get("coupon_code"),
            wallet_paid_amount_irr=data.get("wallet_paid_amount", 0),
            is_wholesale=any(it.get("is_wholesale") for it in items),
            shipping_cost_irr=shipping_cost,
            shipping_method_id=method_id,
            shipping_method_title=method_title,
            delivery_type=infer_delivery_type_from_title(method_title),
            status=OrderStatus.PENDING_PAYMENT.value,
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
                is_wholesale_price=it.get("is_wholesale", False),
            )
            session.add(order_item)

        await session.commit()
        order_id = order.id

    await state.update_data(
        order_id=order_id,
        order_number=order_num,
        assigned_card_id=card.id,
        payment_gateway_type="IRANIAN_CARD",
        assigned_identifier=card.card_number,
        currency="IRT",
        currency_amount=0.0,
        final_total=final_with_delta,
        payment_delta=delta,
    )
    await state.set_state(CheckoutStates.waiting_for_receipt_photo)

    iban_text = f"\n🔹 شماره شبا: <code>{card.iban}</code>" if card.iban else ""
    cost_display = f"{shipping_cost:,.0f} تومان" if shipping_cost > 0 else "رایگان"

    sms_auto_note = ""
    if delta > 0:
        sms_auto_note = (
            "\n⚡ <b>تایید خودکار آنی (۳ ثانیه):</b>\n"
            f"سیستم ما به وب‌هوک پیامک بانک متصل است! لطفاً مبلغ را <b>دقیقاً معادل {final_with_delta:,.0f} تومان</b> واریز فرمایید تا سفارش شما به محض دریافت پیامک بانک به صورت ۱۰۰٪ خودکار تایید و ثبت نهایی شود.\n"
        )

    payment_instruction = (
        "💳 <b>صورتحساب نهایی و کارت اختصاصی پرداخت</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"🔖 <b>شماره سفارش:</b> <code>{order_num}</code>\n"
        f"🛍 <b>جمع کل کالاها:</b> {items_total:,.0f} تومان\n"
        f"🚚 <b>روش ارسال انتخابی:</b> {method_title} ({cost_display})\n"
        f"💰 <b>مبلغ دقیق قابل پرداخت:</b> <b>{final_with_delta:,.0f} تومان</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"🏦 <b>بانک:</b> {card.bank_name}\n"
        f"👤 <b>بنام:</b> {card.cardholder_name}\n"
        f"💳 <b>شماره کارت:</b>\n"
        f"<code>{card.card_number}</code>\n"
        f"<i>(روی شماره کارت ضربه بزنید تا کپی شود)</i>\n"
        f"{iban_text}\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"{sms_auto_note}"
        "📸 <b>دستورالعمل واریز:</b>\n"
        "۱. مبلغ فوق را به شماره کارت بالا واریز فرمایید.\n"
        "۲. پس از واریز، می‌توانید تصویر فیش را نیز ارسال فرمایید.\n"
        "<i>(در صورت واریز مبلغ دقیق، تایید پیامکی ظرف چند ثانیه خودکار انجام خواهد شد)</i>"
    )

    kb_rows = []
    if wallet_balance > 0:
        kb_rows.append(
            [
                InlineKeyboardButton(
                    text=f"💰 پرداخت با کیف پول (موجودی: {wallet_balance:,.0f} ت)",
                    callback_data="checkout_pay_wallet",
                )
            ]
        )
    kb_rows.append(
        [
            InlineKeyboardButton(
                text="💎 پرداخت با رمزارز / تتر (Crypto / USDT)",
                callback_data="checkout_switch_crypto",
            )
        ]
    )
    kb_rows.append(
        [
            InlineKeyboardButton(
                text="🎟 ثبت کد تخفیف", callback_data="checkout_apply_coupon"
            )
        ]
    )

    await target_message.answer(
        payment_instruction, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows)
    )
    await query.answer()


@router.callback_query(F.data == "checkout_pay_wallet")
async def cb_checkout_pay_wallet(query: CallbackQuery, state: FSMContext):
    """Pay full or partial order from user wallet without needing bank card receipt"""
    data = await state.get_data()
    cart = data.get("cart", {})
    items, items_total = await get_cart_details(
        cart, user_telegram_id=query.from_user.id
    )
    if not items:
        await query.answer("سبد خرید شما خالی است!", show_alert=True)
        return

    final_total = data.get("final_total", items_total)

    async with get_session_context() as session:
        u_res = await session.execute(
            select(User).where(User.telegram_id == query.from_user.id)
        )
        user = u_res.scalar_one_or_none()
        if not user or (user.wallet_balance_irr or 0) <= 0:
            await query.answer("موجودی کیف پول شما صفر است.", show_alert=True)
            return

        wallet_balance = user.wallet_balance_irr or 0

        # Full payment scenario
        if wallet_balance >= final_total:
            new_order = await process_full_wallet_payment(
                session, user, items, items_total, final_total, data
            )
            await session.commit()
            order_id = new_order.id

            try:
                await send_new_order_alert(query.bot, session, order_id)
            except Exception as e:
                logger.warning(f"Failed to alert supergroup of wallet order: {e}")

            await state.clear()
            success_msg = (
                f"🎉 <b>سفارش شما با موفقیت ثبت و پرداخت شد!</b>\n"
                f"━━━━━━━━━━━━━━━━━━━\n"
                f"🔖 <b>شماره سفارش:</b> <code>{new_order.order_number}</code>\n"
                f"💰 <b>مبلغ پرداخت‌شده از کیف پول:</b> {final_total:,.0f} تومان\n"
                f"💳 <b>موجودی باقیمانده کیف پول:</b> {user.wallet_balance_irr:,.0f} تومان\n\n"
                f"✅ سفارش شما بدون نیاز به ارسال فیش بانکی تایید اولیه گردید و جهت ارسال به انبار تحویل داده شد."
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
            description="پرداخت بخشی از سفارش با کیف پول",
        )
        session.add(w_tx)
        await session.commit()

        await state.update_data(
            wallet_paid_amount=wallet_deduct, final_total=remaining_to_pay
        )

        await query.answer(
            f"مبلغ {wallet_deduct:,.0f} تومان از کیف پول کسر شد.", show_alert=True
        )
        await query.message.answer(
            f"💰 <b>کسر از کیف پول:</b> مبلغ <b>{wallet_deduct:,.0f} تومان</b> از موجودی شما کسر شد.\n"
            f"مابقی مبلغ: <b>{remaining_to_pay:,.0f} تومان</b> می‌باشد که لطفاً به شماره کارت بالا واریز و فیش را بفرستید."
        )


@router.callback_query(F.data == "checkout_apply_coupon")
async def cb_checkout_apply_coupon(query: CallbackQuery, state: FSMContext):
    """Prompt user to enter discount coupon code"""
    await state.set_state(CheckoutStates.waiting_for_coupon_code)
    await query.message.answer("🎟 لطفاً <b>کد تخفیف</b> خود را تایپ و ارسال فرمایید:")
    await query.answer()


@router.message(CheckoutStates.waiting_for_coupon_code)
async def process_coupon_code(message: Message, state: FSMContext):
    """Validate discount coupon code and update order totals"""
    code = message.text.strip().upper()
    data = await state.get_data()
    cart = data.get("cart", {})
    items, items_total = await get_cart_details(
        cart, user_telegram_id=message.from_user.id
    )
    shipping_cost = data.get("shipping_cost", 0)

    async with get_session_context() as session:
        c_res = await session.execute(select(Coupon).where(Coupon.code == code))
        coupon = c_res.scalar_one_or_none()

        if not coupon:
            await message.answer(
                "❌ کد تخفیف وارد شده معتبر یا فعال نیست. لطفاً کد دیگری بفرستید یا برای ادامه فیش واریز را ارسال نمایید."
            )
            return

        is_c_valid, c_err = coupon.is_valid(items_total)
        if not is_c_valid:
            await message.answer(
                f"❌ {c_err or 'کد تخفیف وارد شده معتبر یا فعال نیست.'}"
            )
            return

        discount = coupon.calculate_discount(items_total)
        if discount <= 0:
            min_str = (
                f"{coupon.min_order_amount_irr:,.0f} تومان"
                if coupon.min_order_amount_irr
                else "مبلغ تعیین شده"
            )
            await message.answer(
                f"❌ حداقل مبلغ سفارش برای استفاده از این کد {min_str} است."
            )
            return

        coupon.used_count += 1
        await session.commit()

    total_after_disc = max(0, items_total - discount)
    final_total = total_after_disc + shipping_cost
    delta = data.get("payment_delta", 0)
    final_with_delta = final_total + delta

    existing_order_id = data.get("order_id")
    if existing_order_id:
        async with get_session_context() as session:
            o_rec = await session.get(Order, existing_order_id)
            if o_rec:
                o_rec.discount_amount_irr = discount
                o_rec.coupon_id = coupon.id
                o_rec.coupon_code = coupon.code
                o_rec.total_amount_irr = final_with_delta
                await session.commit()

    await state.update_data(
        coupon_id=coupon.id,
        coupon_code=coupon.code,
        discount_amount=discount,
        final_total=final_with_delta,
    )
    await state.set_state(CheckoutStates.waiting_for_receipt_photo)

    sms_hint = f" (شامل {delta} تومان خرد جهت تایید خودکار پیامکی)" if delta > 0 else ""
    await message.answer(
        f"✅ <b>کد تخفیف «{coupon.code}» با موفقیت اعمال شد!</b>\n"
        f"🎁 مبلغ تخفیف: <b>{discount:,.0f} تومان</b>\n"
        f"💰 مبلغ نهایی جدید قابل پرداخت: <b>{final_with_delta:,.0f} تومان</b>{sms_hint}\n\n"
        f"لطفاً مبلغ فوق را واریز فرمایید (به محض واریز، تایید خودکار پیامکی انجام خواهد شد)."
    )


@router.callback_query(
    CheckoutStates.waiting_for_payment_gateway, F.data.startswith("gw_choice:")
)
async def process_international_gateway_choice(query: CallbackQuery, state: FSMContext):
    """Handle customer selection of international payment gateway (PayPal, Visa, MasterCard)"""
    gateway_type = query.data.split(":")[1]
    data = await state.get_data()
    currency = data.get("currency", "USD")
    curr_amount = data.get("currency_amount", 0.0)
    sym = "$" if currency == "USD" else "€"

    async with get_session_context() as session:
        account = await get_next_payment_account(session, gateway_type=gateway_type)
        if not account:
            # Fallback to any active account of this type
            await query.answer(
                f"حساب فعالی برای {gateway_type} یافت نشد. به پشتیبانی پیام دهید.",
                show_alert=True,
            )
            return

    await state.update_data(
        payment_gateway_type=gateway_type,
        assigned_card_id=account.id,
        assigned_identifier=account.card_number,
    )
    await state.set_state(CheckoutStates.waiting_for_receipt_photo)

    instr = (
        f"\n📝 <b>راهنما:</b> {account.instructions}" if account.instructions else ""
    )

    if gateway_type == "CRYPTO_WALLET":
        auto_enabled = CryptoGatewayService.is_automated_gateway_enabled()
        memo_info = (
            f"\n🔹 <b>ممو / Destination Tag:</b> <code>{account.iban}</code>\n<i>(حتماً ممو را در کیف‌پول مبدا وارد نمایید)</i>"
            if account.iban
            else ""
        )

        calc_crypto = round(curr_amount, 2)
        await state.update_data(crypto_amount=calc_crypto)

        crypto_kb_rows = []
        if auto_enabled:
            inv = await CryptoGatewayService.create_invoice(
                order_number=f"TMP-{uuid.uuid4().hex[:6].upper()}",
                amount=calc_crypto,
                currency="USD",
                description="International Store Order",
                callback_url=f"{settings.clean_webapp_url}/api/crypto/webhook/{settings.CRYPTO_GATEWAY_PROVIDER.lower()}",
                return_url=f"{settings.clean_webapp_url}/api/crypto/callback/success",
            )
            if inv.get("success") and inv.get("pay_url"):
                crypto_kb_rows.append(
                    [
                        InlineKeyboardButton(
                            text="⚡️ پرداخت آنلاین آنی با رمزارز (Crypto Gateway)",
                            url=inv["pay_url"],
                        )
                    ]
                )

        payment_info = (
            "💎 <b>اطلاعات پرداخت با رمزارز / تتر (Crypto / USDT)</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"💰 <b>مبلغ قابل پرداخت:</b> <b>{calc_crypto:,.2f} USDT</b>\n\n"
            f"🌐 <b>شبکه انتقال:</b> <b>{account.bank_name}</b>\n"
            f"👤 <b>نام ولت:</b> {account.cardholder_name}\n"
            f"📍 <b>آدرس کیف‌پول مقصد:</b>\n"
            f"<code>{account.card_number}</code>\n"
            f"<i>(روی آدرس ضربه بزنید تا کپی شود)</i>\n"
            f"{memo_info}\n"
            f"{instr}\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "📸 <b>دستورالعمل ثبت واریز:</b>\n"
            "۱. مبلغ فوق را به آدرس بالا انتقال دهید (یا از دکمه پرداخت آنلاین استفاده فرمایید).\n"
            "۲. سپس <b>هش تراکنش (TXID)</b> را ارسال کنید یا <b>تصویر رسید پرداخت</b> را بفرستید."
        )
        reply_markup = (
            InlineKeyboardMarkup(inline_keyboard=crypto_kb_rows)
            if crypto_kb_rows
            else None
        )
        await query.message.answer(payment_info, reply_markup=reply_markup)
        await query.answer()
        return

    elif gateway_type == "PAYPAL":
        payment_info = (
            "🅿️ <b>اطلاعات پرداخت با پی‌پال (PayPal)</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"💰 <b>مبلغ قابل پرداخت:</b> <b>{sym}{curr_amount:,.2f} {currency}</b>\n\n"
            f"👤 <b>صاحب حساب پی‌پال:</b> {account.cardholder_name}\n"
            f"📧 <b>ایمیل یا آیدی پی‌پال:</b>\n"
            f"<code>{account.card_number}</code>\n"
            f"<i>(روی ایمیل ضربه بزنید تا کپی شود)</i>\n"
            f"{instr}\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "📸 <b>دستورالعمل نهایی:</b>\n"
            "۱. مبلغ فوق را به حساب پی‌پال بالا انتقال فرمایید.\n"
            "۲. سپس <b>اسکرین‌شات از رسید تراکنش موفق</b> را همینجا ارسال فرمایید."
        )
    else:
        gw_title = (
            "ویزا کارت (Visa Card)"
            if gateway_type == "VISA"
            else "مسترکارت (MasterCard)"
        )
        iban_info = (
            f"\n🔹 سوئیفت / شبا: <code>{account.iban}</code>" if account.iban else ""
        )
        payment_info = (
            f"💳 <b>اطلاعات پرداخت با {gw_title}</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"💰 <b>مبلغ قابل پرداخت:</b> <b>{sym}{curr_amount:,.2f} {currency}</b>\n\n"
            f"🏦 <b>بانک صادرکننده:</b> {account.bank_name}\n"
            f"👤 <b>دارنده کارت:</b> {account.cardholder_name}\n"
            f"💳 <b>شماره کارت:</b>\n"
            f"<code>{account.formatted_card_number}</code>\n"
            f"<i>(روی شماره کارت ضربه بزنید تا کپی شود)</i>\n"
            f"{iban_info}\n"
            f"{instr}\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "📸 <b>دستورالعمل نهایی:</b>\n"
            "۱. مبلغ را به شماره کارت بالا انتقال دهید.\n"
            "۲. سپس <b>تصویر رسید پرداخت</b> را همینجا ارسال فرمایید."
        )

    await query.message.answer(payment_info)
    await query.answer()


@router.callback_query(F.data == "checkout_switch_crypto")
async def cb_checkout_switch_crypto(query: CallbackQuery, state: FSMContext):
    """Switch Iranian or global customer checkout to crypto payment"""
    data = await state.get_data()
    cart = data.get("cart", {})
    items, items_total = await get_cart_details(
        cart, user_telegram_id=query.from_user.id
    )
    if not items:
        await query.answer("سبد خرید شما خالی است!", show_alert=True)
        return

    final_total = data.get("final_total", items_total)
    currency = data.get("currency", "IRT")

    async with get_session_context() as session:
        account = await get_next_payment_account(session, gateway_type="CRYPTO_WALLET")
        auto_enabled = CryptoGatewayService.is_automated_gateway_enabled()

        if not account and not auto_enabled:
            await query.answer(
                "⚠️ در حال حاضر هیچ کیف‌پول یا درگاه رمزارز فعالی در سیستم موجود نیست. لطفاً با کارت به کارت پرداخت فرمایید.",
                show_alert=True,
            )
            return

        calc_crypto = 0.0
        if currency == "IRT":
            from app.services.currency import get_usd_rate

            usd_rate = await get_usd_rate(session) or 95000.0
            calc_crypto = round(final_total / usd_rate, 2)
        else:
            calc_crypto = round(
                data.get("currency_amount", 0.0) or (final_total / 95000.0), 2
            )

    await state.update_data(
        payment_gateway_type="CRYPTO_WALLET",
        assigned_card_id=account.id if account else None,
        assigned_identifier=account.card_number if account else "CRYPTO_AUTOMATED",
        crypto_amount=calc_crypto,
    )
    await state.set_state(CheckoutStates.waiting_for_receipt_photo)

    crypto_kb_rows = []
    if auto_enabled:
        inv = await CryptoGatewayService.create_invoice(
            order_number=f"TMP-{uuid.uuid4().hex[:6].upper()}",
            amount=calc_crypto,
            currency="USD",
            description="خرید از فروشگاه تلگرام",
            callback_url=f"{settings.clean_webapp_url}/api/crypto/webhook/{settings.CRYPTO_GATEWAY_PROVIDER.lower()}",
            return_url=f"{settings.clean_webapp_url}/api/crypto/callback/success",
        )
        if inv.get("success") and inv.get("pay_url"):
            crypto_kb_rows.append(
                [
                    InlineKeyboardButton(
                        text="⚡️ ورود به درگاه پرداخت آنلاین رمزارز", url=inv["pay_url"]
                    )
                ]
            )

    crypto_kb_rows.append(
        [
            InlineKeyboardButton(
                text="💳 بازگشت به کارت به کارت شتاب",
                callback_data="checkout_switch_card",
            )
        ]
    )

    memo_str = (
        f"\n🔹 <b>ممو / Destination Tag:</b> <code>{account.iban}</code>\n<i>(حتماً ممو را در کیف‌پول مبدا وارد نمایید)</i>"
        if (account and account.iban)
        else ""
    )
    instr_str = (
        f"\n📝 <b>راهنما:</b> {account.instructions}"
        if (account and account.instructions)
        else ""
    )
    wallet_addr = account.card_number if account else "درگاه آنلاین فعال است"
    network_str = account.bank_name if account else "درگاه آنلاین چند شبکه‌ای"

    msg = (
        "💎 <b>صورتحساب پرداخت با رمزارز / تتر (Crypto USDT)</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"🛍 <b>مبلغ سفارش:</b> {final_total:,.0f} تومان\n"
        f"💰 <b>مبلغ قابل انتقال:</b> <b>{calc_crypto:,.2f} USDT</b> (تتر معادل)\n\n"
        f"🌐 <b>شبکه انتقال:</b> <b>{network_str}</b>\n"
        f"📍 <b>آدرس کیف‌پول مقصد:</b>\n"
        f"<code>{wallet_addr}</code>\n"
        f"<i>(روی آدرس ضربه بزنید تا کپی شود)</i>\n"
        f"{memo_str}\n"
        f"{instr_str}\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "📸 <b>دستورالعمل ثبت واریز:</b>\n"
        "۱. مبلغ فوق را به آدرس ولت بالا ارسال کنید (یا روی دکمه درگاه آنلاین کلیک نمایید).\n"
        "۲. سپس <b>هش تراکنش (TXID)</b> را ارسال کنید یا <b>تصویر رسید تراکنش</b> را بفرستید."
    )
    await query.message.answer(
        msg, reply_markup=InlineKeyboardMarkup(inline_keyboard=crypto_kb_rows)
    )
    await query.answer()


@router.callback_query(F.data == "checkout_switch_card")
async def cb_checkout_switch_card(query: CallbackQuery, state: FSMContext):
    """Switch back from crypto to Iranian bank card"""
    data = await state.get_data()
    cart = data.get("cart", {})
    items, items_total = await get_cart_details(
        cart, user_telegram_id=query.from_user.id
    )
    if not items:
        await query.answer("سبد خرید شما خالی است!", show_alert=True)
        return

    final_total = data.get("final_total", items_total)
    async with get_session_context() as session:
        card = await get_next_payment_account(session, gateway_type="IRANIAN_CARD")
        if not card:
            await query.answer("کارت بانکی فعالی یافت نشد.", show_alert=True)
            return

    await state.update_data(
        assigned_card_id=card.id,
        payment_gateway_type="IRANIAN_CARD",
        assigned_identifier=card.card_number,
        currency="IRT",
        currency_amount=0.0,
    )
    await state.set_state(CheckoutStates.waiting_for_receipt_photo)

    iban_text = f"\n🔹 شماره شبا: <code>{card.iban}</code>" if card.iban else ""
    payment_instruction = (
        "💳 <b>صورتحساب نهایی و کارت اختصاصی پرداخت</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"💰 <b>مجموع کل قابل پرداخت:</b> <b>{final_total:,.0f} تومان</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"🏦 <b>بانک:</b> {card.bank_name}\n"
        f"👤 <b>بنام:</b> {card.cardholder_name}\n"
        f"💳 <b>شماره کارت:</b>\n"
        f"<code>{card.card_number}</code>\n"
        f"<i>(روی شماره کارت ضربه بزنید تا کپی شود)</i>\n"
        f"{iban_text}\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "📸 لطفاً مبلغ را کارت‌به‌کارت فرمایید و سپس تصویر فیش واریزی را ارسال کنید."
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💎 پرداخت با رمزارز / تتر (Crypto)",
                    callback_data="checkout_switch_crypto",
                )
            ]
        ]
    )
    await query.message.answer(payment_instruction, reply_markup=kb)
    await query.answer()


@router.message(CheckoutStates.waiting_for_receipt_photo, F.photo | F.document)
async def process_receipt_upload(message: Message, state: FSMContext):
    """Receive and save the payment receipt photo"""
    data = await state.get_data()
    existing_order_id = data.get("order_id")

    # If this is a payment receipt for an existing pending order (from bot tracking or TMA)
    if existing_order_id:
        if message.photo:
            photo_obj = message.photo[-1]
            file_id = photo_obj.file_id
        elif (
            message.document
            and message.document.mime_type
            and message.document.mime_type.startswith("image/")
        ):
            file_id = message.document.file_id
        else:
            await message.answer("لطفاً فیش واریزی را به صورت <b>عکس</b> ارسال فرمایید.")
            return

        async with get_session_context() as session:
            o_res = await session.execute(
                select(Order)
                .options(selectinload(Order.user))
                .where(Order.id == existing_order_id)
            )
            order = o_res.scalar_one_or_none()
            if not order:
                await message.answer("سفارش مورد نظر یافت نشد یا منقضی شده است.")
                await state.clear()
                return

            if order.status in [
                OrderStatus.APPROVED.value,
                OrderStatus.PROCESSING.value,
                OrderStatus.SHIPPED.value,
            ]:
                await state.clear()
                await message.answer(
                    f"✅ <b>پرداخت سفارش <code>{order.order_number}</code> قبلاً به‌صورت خودکار تایید شده است!</b>\n"
                    "سفارش شما در صف آماده‌سازی و ارسال قرار دارد و نیازی به ارسال مجدد رسید نیست. 🌸",
                    parse_mode="HTML",
                )
                return

            file_info = await message.bot.get_file(file_id)
            ext = os.path.splitext(file_info.file_path or ".jpg")[1]
            local_filename = f"{order.order_number}{ext}"
            local_path = str(settings.UPLOAD_DIR / "receipts" / local_filename)

            try:
                await message.bot.download_file(
                    file_info.file_path, destination=local_path
                )
            except Exception as e:
                logger.error(f"Failed to download receipt file: {e}")
                local_path = None

            order.receipt_image_url = local_path
            order.receipt_telegram_file_id = file_id
            order.status = OrderStatus.PENDING_APPROVAL.value
            await session.commit()
            order_id = order.id
            order_num = order.order_number
            order_total = order.total_amount_irr
            cust_name = order.shipping_full_name or (
                order.user.full_name if order.user else "مشتری"
            )

        # Post notifications
        async with get_session_context() as session:
            await send_receipt_for_approval(message.bot, session, order_id)

        for admin_id in settings.admin_ids:
            if admin_id:
                try:
                    await message.bot.send_message(
                        chat_id=admin_id,
                        text=(
                            f"🔔 <b>فیش واریزی برای سفارش معلق ثبت شد!</b>\n"
                            f"شماره سفارش: <code>{order_num}</code>\n"
                            f"مبلغ: {order_total:,.0f} تومان\n"
                            f"مشتری: {cust_name}\n"
                            f"جهت تایید فیش به تاپیک فیش‌های واریزی در سوپرگروه مراجعه فرمایید."
                        ),
                        parse_mode="HTML",
                    )
                except Exception as e:
                    logger.warning(f"Could not notify admin {admin_id}: {e}")

        await state.clear()
        await message.answer(
            f"🎉 <b>فیش واریزی شما برای سفارش <code>{order_num}</code> با موفقیت ثبت شد!</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "رسید پرداختی شما به بخش مالی ارسال گردید.\n"
            "به محض تایید، سفارش شما آماده‌سازی و ارسال خواهد شد.\n\n"
            "از صبوری و حسن اعتماد شما سپاسگزاریم. 🌸",
            parse_mode="HTML",
        )
        return

    cart = data.get("cart", {})
    items, total_amount = await get_cart_details(cart)
    card_id = data.get("assigned_card_id")

    if not items or not card_id:
        await message.answer(
            "اطلاعات سفارش منقضی شده است. لطفاً سفارش را مجدداً ثبت کنید."
        )
        await state.clear()
        return

    # Get photo file_id
    if message.photo:
        photo_obj = message.photo[-1]
        file_id = photo_obj.file_id
    elif (
        message.document
        and message.document.mime_type
        and message.document.mime_type.startswith("image/")
    ):
        file_id = message.document.file_id
    else:
        await message.answer("لطفاً فیش واریزی را به صورت <b>عکس</b> ارسال فرمایید.")
        return

    # Generate unique order number
    order_num = f"ORD-{datetime.now(timezone.utc).replace(tzinfo=None).strftime('%y%m%d')}-{uuid.uuid4().hex[:6].upper()}"

    # Download file to local storage
    file_info = await message.bot.get_file(file_id)
    ext = os.path.splitext(file_info.file_path or ".jpg")[1]
    local_filename = f"{order_num}{ext}"
    local_path = str(settings.UPLOAD_DIR / "receipts" / local_filename)

    try:
        await message.bot.download_file(file_info.file_path, destination=local_path)
    except Exception as e:
        logger.error(f"Failed to download receipt file: {e}")
        local_path = None

    # Save order in Database
    async with get_session_context() as session:
        # Find user
        u_res = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = u_res.scalar_one_or_none()
        if not user:
            user = User(
                telegram_id=message.from_user.id,
                username=message.from_user.username,
                full_name=data.get("shipping_name"),
                customer_type=CustomerType.RETAIL.value,
                preferred_currency="IRT",
                is_blocked=False,
                wallet_balance_irr=0,
            )
            session.add(user)
            await session.flush()

        # Update user contact details for future
        user.phone_number = data.get("shipping_phone")
        user.address = data.get("shipping_address")
        user.postal_code = data.get("shipping_postal_code")

        final_amount = data.get("final_total", total_amount)
        items_amount = data.get("items_total", total_amount)
        ship_cost = data.get("shipping_cost", 0)

        order = Order(
            order_number=order_num,
            user_id=user.id,
            bank_card_id=card_id,
            currency=data.get("currency", "IRT"),
            payment_gateway_type=data.get("payment_gateway_type", "IRANIAN_CARD"),
            payment_account_identifier=data.get("assigned_identifier"),
            total_amount_currency=data.get("currency_amount", 0.0),
            crypto_amount=data.get("crypto_amount", 0.0),
            crypto_txid=data.get("crypto_txid"),
            total_amount_irr=final_amount,
            items_total_irr=items_amount,
            discount_amount_irr=data.get("discount_amount", 0),
            coupon_id=data.get("coupon_id"),
            coupon_code=data.get("coupon_code"),
            wallet_paid_amount_irr=data.get("wallet_paid_amount", 0),
            is_wholesale=any(it.get("is_wholesale") for it in items),
            shipping_cost_irr=ship_cost,
            shipping_method_id=data.get("shipping_method_id"),
            shipping_method_title=data.get("shipping_method_title"),
            delivery_type=infer_delivery_type_from_title(data.get("shipping_method_title")),
            status=OrderStatus.PENDING_APPROVAL.value,
            receipt_image_url=local_path,
            receipt_telegram_file_id=file_id,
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

        # Add items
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
                is_wholesale_price=it.get("is_wholesale", False),
            )
            session.add(order_item)

        await session.commit()
        order_id = order.id

    # Post notifications:
    # 1. To Supergroup Orders Topic
    async with get_session_context() as session:
        await send_new_order_alert(message.bot, session, order_id)
        # 2. To Supergroup Receipts Topic (with approve/reject buttons)
        await send_receipt_for_approval(message.bot, session, order_id)

    # 3. Notify Admin Telegram IDs in DM
    for admin_id in settings.admin_ids:
        if admin_id:
            try:
                await message.bot.send_message(
                    chat_id=admin_id,
                    text=(
                        f"🔔 <b>سفارش و فیش جدید ثبت شد!</b>\n"
                        f"شماره سفارش: <code>{order_num}</code>\n"
                        f"مبلغ: {total_amount:,.0f} تومان\n"
                        f"مشتری: {data.get('shipping_name')}\n"
                        f"لطفاً جهت تایید فیش به سوپرگروه یا پنل مدیریت مراجعه فرمایید."
                    ),
                )
            except Exception as e:
                logger.warning(f"Could not notify admin {admin_id}: {e}")

    # Clear state and cart
    await state.clear()

    # Confirm to Customer
    success_msg = (
        "🎉 <b>فیش واریزی شما با موفقیت ثبت شد!</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"🔖 <b>شماره سفارش شما:</b> <code>{order_num}</code>\n"
        f"💰 <b>مبلغ پرداختی:</b> {total_amount:,.0f} تومان\n\n"
        "فیش شما برای بخش مالی و مدیریت ارسال شد.\n"
        "به محض بررسی و تایید، نتیجه از طریق همین ربات به شما اطلاع‌رسانی خواهد شد. ✨\n\n"
        "از اعتماد و خرید شما سپاسگزاریم!"
    )
    await message.answer(success_msg)


@router.message(CheckoutStates.waiting_for_receipt_photo, F.text)
async def process_receipt_or_txid_text(message: Message, state: FSMContext):
    """Handle text message in waiting_for_receipt_photo: accept TXID for crypto, or prompt for photo"""
    text = message.text.strip()
    if text.startswith("/"):
        return

    data = await state.get_data()
    gw_type = data.get("payment_gateway_type", "IRANIAN_CARD")

    if gw_type == "CRYPTO_WALLET" or len(text) >= 16:
        # Save order with crypto_txid without requiring photo upload
        await state.update_data(crypto_txid=text)
        data = await state.get_data()
        cart = data.get("cart", {})
        items, total_amount = await get_cart_details(
            cart, user_telegram_id=message.from_user.id
        )
        if not items:
            await message.answer("سبد خرید شما خالی است!")
            await state.clear()
            return

        order_num = f"ORD-{datetime.now(timezone.utc).replace(tzinfo=None).strftime('%y%m%d')}-{uuid.uuid4().hex[:6].upper()}"

        async with get_session_context() as session:
            u_res = await session.execute(
                select(User).where(User.telegram_id == message.from_user.id)
            )
            user = u_res.scalar_one_or_none()
            if not user:
                user = User(
                    telegram_id=message.from_user.id,
                    username=message.from_user.username,
                    full_name=data.get("shipping_name"),
                    customer_type=CustomerType.RETAIL.value,
                    preferred_currency=data.get("currency", "IRT"),
                    is_blocked=False,
                    wallet_balance_irr=0,
                )
                session.add(user)
                await session.flush()

            user.phone_number = data.get("shipping_phone")
            user.address = data.get("shipping_address")
            user.postal_code = data.get("shipping_postal_code")

            final_amount = data.get("final_total", total_amount)
            items_amount = data.get("items_total", total_amount)
            ship_cost = data.get("shipping_cost", 0)

            order = Order(
                order_number=order_num,
                user_id=user.id,
                bank_card_id=data.get("assigned_card_id"),
                currency=data.get("currency", "IRT"),
                payment_gateway_type="CRYPTO_WALLET",
                payment_account_identifier=data.get("assigned_identifier"),
                total_amount_currency=data.get("currency_amount", 0.0),
                total_amount_irr=final_amount,
                crypto_amount=data.get("crypto_amount", 0.0),
                crypto_txid=text,
                items_total_irr=items_amount,
                discount_amount_irr=data.get("discount_amount", 0),
                coupon_id=data.get("coupon_id"),
                coupon_code=data.get("coupon_code"),
                wallet_paid_amount_irr=data.get("wallet_paid_amount", 0),
                is_wholesale=any(it.get("is_wholesale") for it in items),
                shipping_cost_irr=ship_cost,
                shipping_method_id=data.get("shipping_method_id"),
                shipping_method_title=data.get("shipping_method_title"),
                delivery_type=infer_delivery_type_from_title(data.get("shipping_method_title")),
                status=OrderStatus.PENDING_APPROVAL.value,
                receipt_image_url=None,
                receipt_telegram_file_id=None,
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
                    is_wholesale_price=it.get("is_wholesale", False),
                )
                session.add(order_item)

            await session.commit()
            order_id = order.id

        async with get_session_context() as session:
            await send_new_order_alert(message.bot, session, order_id)
            await send_receipt_for_approval(message.bot, session, order_id)

        await state.clear()

        success_msg = (
            "🎉 <b>هش تراکنش رمزارز شما با موفقیت ثبت شد!</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"🔖 <b>شماره سفارش شما:</b> <code>{order_num}</code>\n"
            f"🔗 <b>هش تراکنش (TXID):</b> <code>{text}</code>\n\n"
            "اطلاعات پرداخت برای بررسی به مدیریت ارسال گردید.\n"
            "به محض تایید در بلاک‌چین و بررسی حساب، نتیجه به شما اطلاع داده خواهد شد. ✨"
        )
        await message.answer(success_msg)
    else:
        await message.answer(
            "⚠️ لطفاً <b>تصویر فیش یا اسکرین‌شات رسید واریزی</b> را ارسال فرمایید.\n"
            "<i>(در صورتی که با رمزارز پرداخت نموده‌اید، هش کامل تراکنش TXID را بفرستید)</i>"
        )


@router.message(CheckoutStates.waiting_for_receipt_photo)
async def invalid_receipt_message(message: Message):
    await message.answer(
        "⚠️ لطفاً تنها <b>تصویر فیش یا رسید واریزی</b> یا <b>هش تراکنش رمزارز (TXID)</b> را ارسال نمایید.\n"
        "اگر مایل به لغو سفارش هستید، دستور /start را ارسال کنید."
    )
