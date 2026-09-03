import logging
from typing import Dict, List, Tuple
from aiogram import Router, F
from aiogram.types import CallbackQuery, Message
from aiogram.fsm.context import FSMContext
from sqlalchemy.future import select

from app.database import get_session_context
from app.models.product import Product
from app.models.user import User
from app.services.currency import get_pricing_config, get_eur_rate
from app.bot.keyboards.inline import get_cart_keyboard

logger = logging.getLogger("store_bot.cart")
router = Router(name="cart_router")

async def get_cart_details(cart_data: Dict[str, int]) -> Tuple[List[dict], int]:
    """Resolves product details and calculates total price for current cart"""
    items = []
    total_amount = 0

    if not cart_data:
        return items, total_amount

    async with get_session_context() as session:
        for prod_id_str, qty in cart_data.items():
            if qty <= 0:
                continue
            prod = await session.get(Product, int(prod_id_str))
            if prod and prod.is_active:
                subtotal = prod.current_price_irr * qty
                total_amount += subtotal
                items.append({
                    "product_id": prod.id,
                    "title": prod.title,
                    "unit_price": prod.current_price_irr,
                    "quantity": qty,
                    "total_price": subtotal,
                    "max_stock": prod.stock_quantity
                })
    return items, total_amount

async def get_user_currency_context(user_id: int) -> Tuple[str, float, float]:
    """Fetch user's preferred currency, usd_rate, and eur_rate"""
    async with get_session_context() as session:
        u_res = await session.execute(select(User).where(User.telegram_id == user_id))
        user = u_res.scalar_one_or_none()
        currency = user.preferred_currency if user else "IRT"
        usd_rate, _, _ = await get_pricing_config(session)
        eur_rate = await get_eur_rate(session)
        return currency, usd_rate, eur_rate

@router.message(F.text == "🛒 سبد خرید")
async def show_cart_from_menu(message: Message, state: FSMContext):
    """View cart from bottom reply menu"""
    data = await state.get_data()
    cart = data.get("cart", {})
    items, total_amount = await get_cart_details(cart)

    if not items:
        await message.answer(
            "🛒 <b>سبد خرید شما در حال حاضر خالی است!</b>\n\n"
            "برای انتخاب و افزودن کالا، گزینه «<b>🛍 کاتالوگ محصولات</b>» را در منوی پایین لمس کنید.",
            parse_mode="HTML"
        )
        return

    currency, usd_rate, eur_rate = await get_user_currency_context(message.from_user.id)
    text = format_cart_message(items, total_amount, currency, usd_rate, eur_rate)
    kb = get_cart_keyboard(items)
    await message.answer(text, reply_markup=kb)

@router.callback_query(F.data == "view_cart")
async def cb_view_cart(query: CallbackQuery, state: FSMContext):
    """View cart from inline button"""
    data = await state.get_data()
    cart = data.get("cart", {})
    items, total_amount = await get_cart_details(cart)

    if not items:
        await query.message.answer(
            "🛒 <b>سبد خرید شما خالی است!</b>\n\nبرای انتخاب کالا به کاتالوگ محصولات مراجعه کنید."
        )
        await query.answer()
        return

    currency, usd_rate, eur_rate = await get_user_currency_context(query.from_user.id)
    text = format_cart_message(items, total_amount, currency, usd_rate, eur_rate)
    kb = get_cart_keyboard(items)
    await query.message.answer(text, reply_markup=kb)
    await query.answer()

@router.callback_query(F.data.startswith("cart_add:"))
async def cb_cart_add(query: CallbackQuery, state: FSMContext):
    """Add 1 to cart"""
    prod_id = int(query.data.split(":")[1])

    async with get_session_context() as session:
        product = await session.get(Product, prod_id)
        if not product or product.stock_quantity <= 0:
            await query.answer("متاسفانه موجودی این کالا به پایان رسیده است.", show_alert=True)
            return

        data = await state.get_data()
        cart = data.get("cart", {})
        curr_qty = cart.get(str(prod_id), 0)

        if curr_qty + 1 > product.stock_quantity:
            await query.answer(f"حداکثر موجودی قابل سفارش {product.stock_quantity} عدد است.", show_alert=True)
            return

        cart[str(prod_id)] = curr_qty + 1
        await state.update_data(cart=cart)

        await query.answer(f"«{product.title[:20]}» به سبد خرید اضافه شد.")

    # Refresh cart view if user was viewing cart
    items, total_amount = await get_cart_details(cart)
    if query.message.text and "سبد خرید شما" in query.message.text:
        currency, usd_rate, eur_rate = await get_user_currency_context(query.from_user.id)
        text = format_cart_message(items, total_amount, currency, usd_rate, eur_rate)
        kb = get_cart_keyboard(items)
        await query.message.edit_text(text, reply_markup=kb)

@router.callback_query(F.data.startswith("cart_sub:"))
async def cb_cart_sub(query: CallbackQuery, state: FSMContext):
    """Subtract 1 from cart"""
    prod_id = int(query.data.split(":")[1])
    data = await state.get_data()
    cart = data.get("cart", {})
    curr_qty = cart.get(str(prod_id), 0)

    if curr_qty > 1:
        cart[str(prod_id)] = curr_qty - 1
    elif curr_qty == 1:
        cart.pop(str(prod_id), None)

    await state.update_data(cart=cart)
    await query.answer("یک عدد از سفارش شما کسر گردید.")

    items, total_amount = await get_cart_details(cart)
    if not items:
        await query.message.edit_text("🛒 سبد خرید شما خالی شد.")
    else:
        currency, usd_rate, eur_rate = await get_user_currency_context(query.from_user.id)
        text = format_cart_message(items, total_amount, currency, usd_rate, eur_rate)
        kb = get_cart_keyboard(items)
        await query.message.edit_text(text, reply_markup=kb)

@router.callback_query(F.data.startswith("cart_del:"))
async def cb_cart_del(query: CallbackQuery, state: FSMContext):
    """Delete item completely from cart"""
    prod_id = int(query.data.split(":")[1])
    data = await state.get_data()
    cart = data.get("cart", {})
    cart.pop(str(prod_id), None)
    await state.update_data(cart=cart)
    await query.answer("کالا از سبد خرید حذف شد.")

    items, total_amount = await get_cart_details(cart)
    if not items:
        await query.message.edit_text("🛒 سبد خرید شما خالی شد.")
    else:
        currency, usd_rate, eur_rate = await get_user_currency_context(query.from_user.id)
        text = format_cart_message(items, total_amount, currency, usd_rate, eur_rate)
        kb = get_cart_keyboard(items)
        await query.message.edit_text(text, reply_markup=kb)

@router.callback_query(F.data == "cart_clear")
async def cb_cart_clear(query: CallbackQuery, state: FSMContext):
    """Clear all items in cart"""
    await state.update_data(cart={})
    await query.message.edit_text("🗑 <b>سبد خرید شما کاملاً خالی شد.</b>")
    await query.answer("سبد خرید خالی شد.")

def format_cart_message(
    items: List[dict],
    total_amount: int,
    currency: str = "IRT",
    usd_rate: float = 93000.0,
    eur_rate: float = 100000.0
) -> str:
    lines = ["🛒 <b>پیش‌فاکتور سبد خرید شما:</b>\n━━━━━━━━━━━━━━━━━━━"]
    curr = (currency or "IRT").upper()
    for idx, it in enumerate(items, start=1):
        if curr == "USD":
            u_pr = it['unit_price'] / (usd_rate or 1.0)
            t_pr = it['total_price'] / (usd_rate or 1.0)
            price_sub = f"${u_pr:,.2f}"
            price_tot = f"${t_pr:,.2f} USD"
        elif curr == "EUR":
            u_pr = it['unit_price'] / (eur_rate or 1.0)
            t_pr = it['total_price'] / (eur_rate or 1.0)
            price_sub = f"€{u_pr:,.2f}"
            price_tot = f"€{t_pr:,.2f} EUR"
        else:
            price_sub = f"{it['unit_price']:,.0f} ت"
            price_tot = f"{it['total_price']:,.0f} تومان"

        lines.append(
            f"<b>{idx}. {it['title']}</b>\n"
            f"   تعداد: <b>{it['quantity']} عدد</b> × {price_sub}\n"
            f"   جمع: <b>{price_tot}</b>"
        )
    lines.append("━━━━━━━━━━━━━━━━━━━")
    if curr == "USD":
        val_usd = total_amount / (usd_rate or 1.0)
        lines.append(f"💰 <b>مبلغ قابل پرداخت:</b> <b>${val_usd:,.2f} USD</b> ({total_amount:,.0f} تومان)")
    elif curr == "EUR":
        val_eur = total_amount / (eur_rate or 1.0)
        lines.append(f"💰 <b>مبلغ قابل پرداخت:</b> <b>€{val_eur:,.2f} EUR</b> ({total_amount:,.0f} تومان)")
    else:
        lines.append(f"💰 <b>مبلغ قابل پرداخت:</b> <b>{total_amount:,.0f} تومان</b>")
    lines.append("\nجهت نهایی‌سازی سفارش، روی دکمه «ثبت سفارش و پرداخت» کلیک کنید.")
    return "\n".join(lines)
