import logging
from typing import Dict, List, Tuple, Optional
from aiogram import Router, F
from aiogram.types import CallbackQuery, Message, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from aiogram.filters import Command
from sqlalchemy.future import select

from app.database import get_session_context
from app.models.product import Product, ProductVariation
from app.models.user import User
from app.services.currency import get_pricing_config, get_eur_rate, DEFAULT_EUR_USD_RATE
from app.bot.keyboards.inline import get_cart_keyboard

logger = logging.getLogger("store_bot.cart")
router = Router(name="cart_router")

async def get_cart_details(cart_data: Dict[str, int], user_telegram_id: Optional[int] = None) -> Tuple[List[dict], int]:
    """Resolves product details and calculates total price (in cents) for current cart"""
    items = []
    total_amount = 0

    if not cart_data:
        return items, total_amount

    async with get_session_context() as session:
        is_user_wholesale = False
        if user_telegram_id:
            u_res = await session.execute(select(User).where(User.telegram_id == user_telegram_id))
            user = u_res.scalar_one_or_none()
            if user and user.customer_type == "WHOLESALE":
                is_user_wholesale = True

        for cart_key, qty in cart_data.items():
            if qty <= 0:
                continue
            parts = str(cart_key).split(":")
            prod_id = int(parts[0])
            var_id = int(parts[1]) if len(parts) > 1 else None

            prod = await session.get(Product, prod_id)
            if not prod or not prod.is_active:
                continue

            if var_id:
                var = await session.get(ProductVariation, var_id)
                if not var or not var.is_active:
                    continue
                min_q = var.min_wholesale_quantity or 1
                ws_price = var.wholesale_price_irr
                is_ws = (is_user_wholesale or qty >= min_q) and (ws_price is not None and ws_price > 0)
                unit_price = ws_price if is_ws else var.current_price_irr
                title = f"{prod.title} ({var.title})"
                max_stock = var.stock_quantity
                var_title = var.title
            else:
                min_q = prod.min_wholesale_quantity or 1
                ws_price = prod.wholesale_price_irr
                is_ws = (is_user_wholesale or qty >= min_q) and (ws_price is not None and ws_price > 0)
                unit_price = ws_price if is_ws else prod.current_price_irr
                title = prod.title
                max_stock = prod.stock_quantity
                var_title = None

            subtotal = unit_price * qty
            total_amount += subtotal
            items.append({
                "cart_key": cart_key,
                "product_id": prod.id,
                "variation_id": var_id,
                "variation_title": var_title,
                "title": title,
                "unit_price": unit_price,
                "quantity": qty,
                "total_price": subtotal,
                "max_stock": max_stock,
                "is_wholesale": is_ws
            })
    return items, total_amount

async def get_user_currency_context(user_id: int) -> Tuple[str, float, float]:
    """Fetch user's preferred currency, usd_rate (1.0), and eur_rate"""
    async with get_session_context() as session:
        u_res = await session.execute(select(User).where(User.telegram_id == user_id))
        user = u_res.scalar_one_or_none()
        currency = user.preferred_currency if user and user.preferred_currency in ["USD", "EUR"] else "USD"
        eur_rate = await get_eur_rate(session)
        return currency, 1.0, eur_rate

@router.message(Command("cart"))
@router.message(F.text.in_(["🛒 Cart", "🛒 سبد خرید"]))
async def show_cart_from_menu(message: Message, state: FSMContext):
    """Direct user to the modern Mini App cart"""
    from aiogram.types import WebAppInfo
    web_url = settings.clean_webapp_url
    is_https = settings.WEBAPP_URL.strip().startswith("https://")
    btn = (
        InlineKeyboardButton(
            text="🛒 Open Cart in Mini App",
            web_app=WebAppInfo(url=f"{web_url}#cart"),
        )
        if is_https
        else InlineKeyboardButton(
            text="🛒 Open Cart",
            url=web_url,
        )
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[btn]])
    await message.answer(
        f"🛒 <b>{settings.STORE_NAME} Shopping Cart</b>\n\n"
        f"Manage cart items, coupon discounts, wallet balance, and fast checkout directly inside our <b>Telegram Mini App</b>.\n\n"
        f"👇 Tap below to view your cart & checkout:",
        reply_markup=kb,
        parse_mode="HTML",
    )

@router.callback_query(F.data == "view_cart")
async def cb_view_cart(query: CallbackQuery, state: FSMContext):
    """View cart from inline button"""
    data = await state.get_data()
    cart = data.get("cart", {})
    items, total_amount = await get_cart_details(cart, user_telegram_id=query.from_user.id)

    if not items:
        await query.message.answer(
            "🛒 <b>Your cart is empty!</b>\n\nExplore our catalog to select products.",
            parse_mode="HTML"
        )
        await query.answer()
        return

    currency, usd_rate, eur_rate = await get_user_currency_context(query.from_user.id)
    text = format_cart_message(items, total_amount, currency, eur_rate)
    kb = get_cart_keyboard(items)
    await query.message.answer(text, reply_markup=kb, parse_mode="HTML")
    await query.answer()

@router.callback_query(F.data.startswith("prod_vars:"))
async def cb_show_product_variations(query: CallbackQuery):
    """Shows all variations for a variable product with price and stock"""
    prod_id = int(query.data.split(":")[1])
    async with get_session_context() as session:
        product = await session.get(Product, prod_id)
        if not product or not product.is_active:
            await query.answer("Product not found.", show_alert=True)
            return

        currency, usd_rate, eur_rate = await get_user_currency_context(query.from_user.id)

        is_cat = getattr(product, "is_catalog", False)
        buttons = []
        for v in product.variations:
            if not v.is_active:
                continue
            if is_cat:
                btn_text = f"📩 {v.title} | Price Inquiry"
                cb_data = f"inquire_var:{product.id}:{v.id}"
            else:
                stock_badge = f"{v.stock_quantity} in stock" if v.stock_quantity > 0 else "Out of stock"
                price_val = float(v.current_price_irr or 0) / 100.0
                if currency == "EUR":
                    p_val = price_val * (eur_rate or DEFAULT_EUR_USD_RATE)
                    price_str = f"€{p_val:,.2f}"
                else:
                    price_str = f"${price_val:,.2f}"

                if v.stock_quantity > 0:
                    btn_text = f"➕ {v.title} | {price_str} ({stock_badge})"
                    cb_data = f"var_add:{product.id}:{v.id}"
                else:
                    btn_text = f"❌ {v.title} ({stock_badge})"
                    cb_data = "noop"
            buttons.append([InlineKeyboardButton(text=btn_text, callback_data=cb_data)])

        back_row = [InlineKeyboardButton(text="🔙 Back to Product", callback_data=f"prod:{product.id}")]
        if not is_cat:
            back_row.append(InlineKeyboardButton(text="🛒 View Cart", callback_data="view_cart"))
        buttons.append(back_row)

        prompt_text = "Please tap an option below to submit a price inquiry 👇" if is_cat else "Please tap an option below to add to your cart 👇"
        msg_text = (
            f"⚙️ <b>Select Option / Variation:</b>\n"
            f"🛍 <b>{product.title}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"{prompt_text}"
        )
        await query.message.edit_text(msg_text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons), parse_mode="HTML")
        await query.answer()

@router.callback_query(F.data.startswith("var_add:"))
async def cb_var_add(query: CallbackQuery, state: FSMContext):
    """Add a specific product variation to cart"""
    parts = query.data.split(":")
    prod_id = int(parts[1])
    var_id = int(parts[2])
    cart_key = f"{prod_id}:{var_id}"

    async with get_session_context() as session:
        product = await session.get(Product, prod_id)
        variation = await session.get(ProductVariation, var_id)
        if not product or not product.is_active or not variation or not variation.is_active:
            await query.answer("This product or variation is no longer available.", show_alert=True)
            return
        if getattr(product, "is_sale_upcoming", False):
            await query.answer(
                "فروش این کالا هنوز آغاز نشده است و خرید آن قفل می‌باشد. ⏳", show_alert=True
            )
            return
        if getattr(product, "is_catalog", False):
            await query.answer("This product is in catalog mode (price inquiry only).", show_alert=True)
            return
        if variation.stock_quantity <= 0:
            await query.answer("Sorry, this option is currently out of stock.", show_alert=True)
            return

        data = await state.get_data()
        cart = data.get("cart", {})
        curr_qty = cart.get(cart_key, 0)
        if curr_qty + 1 > variation.stock_quantity:
            await query.answer(f"Maximum available quantity is {variation.stock_quantity}.", show_alert=True)
            return

        cart[cart_key] = curr_qty + 1
        await state.update_data(cart=cart)
        await query.answer(f"«{variation.title}» added to cart! ✅")

    # Refresh or show cart
    items, total_amount = await get_cart_details(cart, user_telegram_id=query.from_user.id)
    currency, usd_rate, eur_rate = await get_user_currency_context(query.from_user.id)
    text = format_cart_message(items, total_amount, currency, eur_rate)
    kb = get_cart_keyboard(items)
    await query.message.answer(text, reply_markup=kb, parse_mode="HTML")

@router.callback_query(F.data.startswith("sale_locked:"))
async def cb_sale_locked_alert(query: CallbackQuery):
    """Handle tap on locked sale button in bot"""
    prod_id = int(query.data.split(":")[1])
    async with get_session_context() as session:
        product = await session.get(Product, prod_id)
        starts_msg = ""
        if product and product.sale_starts_at:
            starts_msg = f"\nزمان شروع فروش: {product.sale_starts_at.strftime('%Y-%m-%d %H:%M')}"
        await query.answer(
            f"⏳ فروش این محصول هنوز آغاز نشده است و دکمه خرید تا اتمام شمارنده قفل می‌باشد.{starts_msg}",
            show_alert=True,
        )


@router.callback_query(F.data.startswith("cart_add:"))
async def cb_cart_add(query: CallbackQuery, state: FSMContext):
    """Add 1 to cart (supports both simple products and variations)"""
    cart_key = query.data.split(":", 1)[1]
    parts = cart_key.split(":")
    prod_id = int(parts[0])
    var_id = int(parts[1]) if len(parts) > 1 else None

    async with get_session_context() as session:
        product = await session.get(Product, prod_id)
        if not product or not product.is_active:
            await query.answer("This product is no longer available.", show_alert=True)
            return
        if getattr(product, "is_sale_upcoming", False):
            await query.answer(
                "فروش این کالا هنوز آغاز نشده است و خرید آن قفل می‌باشد. ⏳", show_alert=True
            )
            return
        if getattr(product, "is_catalog", False):
            await query.answer("This product is in catalog mode (price inquiry only) and cannot be added to cart.", show_alert=True)
            return

        if var_id:
            variation = await session.get(ProductVariation, var_id)
            if not variation or not variation.is_active or variation.stock_quantity <= 0:
                await query.answer("Insufficient stock for this option.", show_alert=True)
                return
            max_qty = variation.stock_quantity
            item_name = f"{product.title} ({variation.title})"
        else:
            if product.stock_quantity <= 0:
                await query.answer("Sorry, this item is out of stock.", show_alert=True)
                return
            max_qty = product.stock_quantity
            item_name = product.title

        data = await state.get_data()
        cart = data.get("cart", {})
        curr_qty = cart.get(cart_key, 0)

        if curr_qty + 1 > max_qty:
            await query.answer(f"Maximum available quantity is {max_qty}.", show_alert=True)
            return

        cart[cart_key] = curr_qty + 1
        await state.update_data(cart=cart)
        await query.answer(f"«{item_name[:20]}» added to cart.")

    # Refresh cart view if user was viewing cart
    items, total_amount = await get_cart_details(cart, user_telegram_id=query.from_user.id)
    if query.message.text and "Your Cart" in query.message.text:
        currency, usd_rate, eur_rate = await get_user_currency_context(query.from_user.id)
        text = format_cart_message(items, total_amount, currency, eur_rate)
        kb = get_cart_keyboard(items)
        await query.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        currency, usd_rate, eur_rate = await get_user_currency_context(query.from_user.id)
        text = format_cart_message(items, total_amount, currency, eur_rate)
        kb = get_cart_keyboard(items)
        await query.message.edit_text(text, reply_markup=kb, parse_mode="HTML")

@router.callback_query(F.data.startswith("cart_sub:"))
async def cb_cart_sub(query: CallbackQuery, state: FSMContext):
    """Subtract 1 from cart"""
    cart_key = query.data.split(":", 1)[1]
    data = await state.get_data()
    cart = data.get("cart", {})
    curr_qty = cart.get(cart_key, 0)

    if curr_qty > 1:
        cart[cart_key] = curr_qty - 1
    elif curr_qty == 1:
        cart.pop(cart_key, None)

    await state.update_data(cart=cart)
    await query.answer("Item quantity decreased.")

    items, total_amount = await get_cart_details(cart, user_telegram_id=query.from_user.id)
    if not items:
        await query.message.edit_text("🛒 <b>Your cart is now empty.</b>", parse_mode="HTML")
    else:
        currency, usd_rate, eur_rate = await get_user_currency_context(query.from_user.id)
        text = format_cart_message(items, total_amount, currency, eur_rate)
        kb = get_cart_keyboard(items)
        await query.message.edit_text(text, reply_markup=kb, parse_mode="HTML")

@router.callback_query(F.data.startswith("cart_del:"))
async def cb_cart_del(query: CallbackQuery, state: FSMContext):
    """Delete item completely from cart"""
    cart_key = query.data.split(":", 1)[1]
    data = await state.get_data()
    cart = data.get("cart", {})
    cart.pop(cart_key, None)
    await state.update_data(cart=cart)
    await query.answer("Item removed from cart.")

    items, total_amount = await get_cart_details(cart, user_telegram_id=query.from_user.id)
    if not items:
        await query.message.edit_text("🛒 <b>Your cart is now empty.</b>", parse_mode="HTML")
    else:
        currency, usd_rate, eur_rate = await get_user_currency_context(query.from_user.id)
        text = format_cart_message(items, total_amount, currency, eur_rate)
        kb = get_cart_keyboard(items)
        await query.message.edit_text(text, reply_markup=kb, parse_mode="HTML")

@router.callback_query(F.data == "cart_clear")
async def cb_cart_clear(query: CallbackQuery, state: FSMContext):
    """Clear all items in cart"""
    await state.update_data(cart={})
    await query.message.edit_text("🗑 <b>Your cart has been completely cleared.</b>", parse_mode="HTML")
    await query.answer("Cart cleared.")

def format_cart_message(
    items: List[dict],
    total_amount: int,
    currency: str = "USD",
    eur_rate: float = DEFAULT_EUR_USD_RATE
) -> str:
    lines = ["🛒 <b>Your Cart Summary:</b>\n━━━━━━━━━━━━━━━━━━━"]
    curr = (currency or "USD").upper()
    total_usd = float(total_amount) / 100.0
    total_eur = total_usd * (eur_rate or DEFAULT_EUR_USD_RATE)

    for idx, it in enumerate(items, start=1):
        u_usd = float(it['unit_price']) / 100.0
        t_usd = float(it['total_price']) / 100.0
        if curr == "EUR":
            u_eur = u_usd * (eur_rate or DEFAULT_EUR_USD_RATE)
            t_eur = t_usd * (eur_rate or DEFAULT_EUR_USD_RATE)
            price_sub = f"€{u_eur:,.2f}"
            price_tot = f"€{t_eur:,.2f} EUR"
        else:
            price_sub = f"${u_usd:,.2f}"
            price_tot = f"${t_usd:,.2f} USD"

        lines.append(
            f"<b>{idx}. {it['title']}</b>\n"
            f"   Qty: <b>{it['quantity']}x</b> × {price_sub}\n"
            f"   Subtotal: <b>{price_tot}</b>"
        )
    lines.append("━━━━━━━━━━━━━━━━━━━")
    if curr == "EUR":
        lines.append(f"💰 <b>Total Payable:</b> <b>€{total_eur:,.2f} EUR</b> (approx. ${total_usd:,.2f} USD)")
    else:
        lines.append(f"💰 <b>Total Payable:</b> <b>${total_usd:,.2f} USD</b> (approx. €{total_eur:,.2f} EUR)")

    lines.append("\nTap «<b>Proceed to Checkout</b>» below to place your order.")
    return "\n".join(lines)
