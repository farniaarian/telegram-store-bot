import logging
from typing import Dict, List, Tuple, Optional
from aiogram import Router, F
from aiogram.types import (
    CallbackQuery,
    Message,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from aiogram.fsm.context import FSMContext
from aiogram.filters import Command
from sqlalchemy.future import select

from app.database import get_session_context
from app.models.product import Product, ProductVariation
from app.models.user import User
from app.services.currency import get_pricing_config, get_eur_rate
from app.bot.keyboards.inline import get_cart_keyboard

logger = logging.getLogger("store_bot.cart")
router = Router(name="cart_router")


async def get_cart_details(
    cart_data: Dict[str, int], user_telegram_id: Optional[int] = None
) -> Tuple[List[dict], int]:
    """
    Given {cart_key: quantity}, fetch products/variations from DB and calculate totals.
    Applies visitor and wholesale pricing where applicable.
    """
    items = []
    total_amount = 0

    if not cart_data:
        return items, total_amount

    async with get_session_context() as session:
        is_user_wholesale = False
        is_user_visitor = False
        if user_telegram_id:
            u_res = await session.execute(
                select(User).where(User.telegram_id == user_telegram_id)
            )
            user = u_res.scalar_one_or_none()
            if user:
                is_user_wholesale = user.is_wholesale
                is_user_visitor = user.is_visitor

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
                unit_price = var.get_effective_price(
                    is_wholesale=is_user_wholesale,
                    is_visitor=is_user_visitor,
                    quantity=qty,
                )
                is_special = unit_price < var.current_price_irr
                title = f"{prod.title} ({var.title})"
                max_stock = var.stock_quantity
                var_title = var.title
            else:
                unit_price = prod.get_effective_price(
                    is_wholesale=is_user_wholesale,
                    is_visitor=is_user_visitor,
                    quantity=qty,
                )
                is_special = unit_price < prod.current_price_irr
                title = prod.title
                max_stock = prod.stock_quantity
                var_title = None

            subtotal = unit_price * qty
            total_amount += subtotal
            items.append(
                {
                    "cart_key": cart_key,
                    "product_id": prod.id,
                    "variation_id": var_id,
                    "variation_title": var_title,
                    "title": title,
                    "unit_price": unit_price,
                    "quantity": qty,
                    "total_price": subtotal,
                    "max_stock": max_stock,
                    "is_wholesale": is_special,
                }
            )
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


@router.message(Command("cart"))
@router.message(F.text == "🛒 سبد خرید")
async def show_cart_from_menu(message: Message, state: FSMContext):
    """Direct user to the modern Mini App cart"""
    from aiogram.types import WebAppInfo
    web_url = settings.clean_webapp_url
    is_https = settings.WEBAPP_URL.strip().startswith("https://")
    btn = (
        InlineKeyboardButton(
            text="🛒 مشاهده سبد خرید در مینی‌اپ",
            web_app=WebAppInfo(url=f"{web_url}#cart"),
        )
        if is_https
        else InlineKeyboardButton(
            text="🛒 ورود به سبد خرید",
            url=web_url,
        )
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[btn]])
    await message.answer(
        f"🛒 <b>سبد خرید اختصاصی مینی‌اپ {settings.STORE_NAME}</b>\n\n"
        f"مدیریت اقلام، اعمال کوپن تخفیف، استفاده از کیف پول و پرداخت سریع در <b>مینی‌اپ فروشگاه</b> در دسترس شماست.\n\n"
        f"👇 برای مشاهده و تسویه سبد خرید دکمه زیر را لمس نمایید:",
        reply_markup=kb,
        parse_mode="HTML",
    )


@router.callback_query(F.data == "view_cart")
async def cb_view_cart(query: CallbackQuery, state: FSMContext):
    """View cart from inline button"""
    data = await state.get_data()
    cart = data.get("cart", {})
    items, total_amount = await get_cart_details(
        cart, user_telegram_id=query.from_user.id
    )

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


@router.callback_query(F.data.startswith("prod_vars:"))
async def cb_show_product_variations(query: CallbackQuery):
    """Shows all variations for a variable product with price and stock"""
    prod_id = int(query.data.split(":")[1])
    async with get_session_context() as session:
        product = await session.get(Product, prod_id)
        if not product or not product.is_active:
            await query.answer("محصول یافت نشد.", show_alert=True)
            return

        currency, usd_rate, eur_rate = await get_user_currency_context(
            query.from_user.id
        )

        is_cat = getattr(product, "is_catalog", False)
        buttons = []
        for v in product.variations:
            if not v.is_active:
                continue
            if is_cat:
                btn_text = f"📩 {v.title} | استعلام قیمت"
                cb_data = f"inquire_var:{product.id}:{v.id}"
            else:
                stock_badge = (
                    f"{v.stock_quantity} عدد" if v.stock_quantity > 0 else "ناموجود"
                )
                if currency == "USD":
                    p_val = v.current_price_irr / (usd_rate or 1.0)
                    price_str = f"${p_val:,.1f}"
                elif currency == "EUR":
                    p_val = v.current_price_irr / (eur_rate or 1.0)
                    price_str = f"€{p_val:,.1f}"
                else:
                    price_str = f"{v.current_price_irr:,.0f} ت"

                if v.stock_quantity > 0:
                    btn_text = f"➕ {v.title} | {price_str} ({stock_badge})"
                    cb_data = f"var_add:{product.id}:{v.id}"
                else:
                    btn_text = f"❌ {v.title} ({stock_badge})"
                    cb_data = "noop"
            buttons.append([InlineKeyboardButton(text=btn_text, callback_data=cb_data)])

        back_row = [
            InlineKeyboardButton(
                text="🔙 بازگشت به محصول", callback_data=f"prod:{product.id}"
            )
        ]
        if not is_cat:
            back_row.append(
                InlineKeyboardButton(text="🛒 سبد خرید", callback_data="view_cart")
            )
        buttons.append(back_row)

        prompt_text = (
            "لطفاً گزینه مورد نظر خود را جهت ثبت استعلام قیمت لمس فرمایید 👇"
            if is_cat
            else "لطفاً گزینه مورد نظر خود را جهت افزودن به سبد خرید لمس کنید 👇"
        )
        msg_text = (
            f"⚙️ <b>انتخاب ویژگی و مشخصات:</b>\n"
            f"🛍 <b>{product.title}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"{prompt_text}"
        )
        if query.message.photo:
            try:
                await query.message.delete()
            except Exception:
                pass
            await query.message.answer(
                msg_text,
                reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
                parse_mode="HTML",
            )
        else:
            try:
                await query.message.edit_text(
                    msg_text,
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
                    parse_mode="HTML",
                )
            except Exception:
                await query.message.answer(
                    msg_text,
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
                    parse_mode="HTML",
                )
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
        if (
            not product
            or not product.is_active
            or not variation
            or not variation.is_active
        ):
            await query.answer(
                "این مشخصه یا محصول دیگر در دسترس نیست.", show_alert=True
            )
            return
        if getattr(product, "is_sale_upcoming", False):
            await query.answer(
                "فروش این کالا هنوز آغاز نشده است و خرید آن قفل می‌باشد. ⏳", show_alert=True
            )
            return
        if getattr(product, "is_catalog", False):
            await query.answer(
                "این کالا در حالت کاتالوگ (استعلام قیمت) است.", show_alert=True
            )
            return
        if variation.stock_quantity <= 0:
            await query.answer(
                "متاسفانه موجودی این تنوع به پایان رسیده است.", show_alert=True
            )
            return

        data = await state.get_data()
        cart = data.get("cart", {})
        curr_qty = cart.get(cart_key, 0)
        if curr_qty + 1 > variation.stock_quantity:
            await query.answer(
                f"حداکثر موجودی قابل سفارش {variation.stock_quantity} عدد است.",
                show_alert=True,
            )
            return

        cart[cart_key] = curr_qty + 1
        await state.update_data(cart=cart)
        await query.answer(f"«{variation.title}» به سبد خرید اضافه شد. ✅")

    # Refresh or show cart
    items, total_amount = await get_cart_details(
        cart, user_telegram_id=query.from_user.id
    )
    currency, usd_rate, eur_rate = await get_user_currency_context(query.from_user.id)
    text = format_cart_message(items, total_amount, currency, usd_rate, eur_rate)
    kb = get_cart_keyboard(items)
    await query.message.answer(text, reply_markup=kb)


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
            await query.answer("این کالا در دسترس نیست.", show_alert=True)
            return
        if getattr(product, "is_sale_upcoming", False):
            await query.answer(
                "فروش این کالا هنوز آغاز نشده است و خرید آن قفل می‌باشد. ⏳", show_alert=True
            )
            return
        if getattr(product, "is_catalog", False):
            await query.answer(
                "این کالا در حالت کاتالوگ (استعلام قیمت) است و امکان افزودن به سبد خرید را ندارد.",
                show_alert=True,
            )
            return

        if var_id:
            variation = await session.get(ProductVariation, var_id)
            if (
                not variation
                or not variation.is_active
                or variation.stock_quantity <= 0
            ):
                await query.answer("موجودی این تنوع کافی نیست.", show_alert=True)
                return
            max_qty = variation.stock_quantity
            item_name = f"{product.title} ({variation.title})"
        else:
            if product.stock_quantity <= 0:
                await query.answer(
                    "متاسفانه موجودی این کالا به پایان رسیده است.", show_alert=True
                )
                return
            max_qty = product.stock_quantity
            item_name = product.title

        data = await state.get_data()
        cart = data.get("cart", {})
        curr_qty = cart.get(cart_key, 0)

        if curr_qty + 1 > max_qty:
            await query.answer(
                f"حداکثر موجودی قابل سفارش {max_qty} عدد است.", show_alert=True
            )
            return

        cart[cart_key] = curr_qty + 1
        await state.update_data(cart=cart)
        await query.answer(f"«{item_name[:20]}» به سبد اضافه شد.")

    # Refresh cart view if user was viewing cart
    items, total_amount = await get_cart_details(
        cart, user_telegram_id=query.from_user.id
    )
    if query.message.text and "سبد خرید شما" in query.message.text:
        currency, usd_rate, eur_rate = await get_user_currency_context(
            query.from_user.id
        )
        text = format_cart_message(items, total_amount, currency, usd_rate, eur_rate)
        kb = get_cart_keyboard(items)
        await query.message.edit_text(text, reply_markup=kb)
    elif not var_id:
        try:
            from app.models.wishlist import WishlistItem
            from app.bot.keyboards.inline import get_product_detail_keyboard

            async with get_session_context() as refresh_session:
                u_res = await refresh_session.execute(
                    select(User).where(User.telegram_id == query.from_user.id)
                )
                u = u_res.scalar_one_or_none()
                is_wish = False
                if u:
                    w_res = await refresh_session.execute(
                        select(WishlistItem).where(
                            WishlistItem.user_id == u.id,
                            WishlistItem.product_id == prod_id,
                        )
                    )
                    is_wish = w_res.scalar_one_or_none() is not None
                prod = await refresh_session.get(Product, prod_id)
                if prod:
                    kb = get_product_detail_keyboard(
                        prod,
                        in_cart_qty=cart.get(str(prod_id), 0),
                        is_wishlisted=is_wish,
                    )
                    await query.message.edit_reply_markup(reply_markup=kb)
        except Exception:
            pass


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
    await query.answer("یک عدد از سفارش شما کسر گردید.")

    items, total_amount = await get_cart_details(
        cart, user_telegram_id=query.from_user.id
    )
    if not items and query.message.text and "سبد خرید شما" in query.message.text:
        await query.message.edit_text("🛒 سبد خرید شما خالی شد.")
    elif query.message.text and "سبد خرید شما" in query.message.text:
        currency, usd_rate, eur_rate = await get_user_currency_context(
            query.from_user.id
        )
        text = format_cart_message(items, total_amount, currency, usd_rate, eur_rate)
        kb = get_cart_keyboard(items)
        await query.message.edit_text(text, reply_markup=kb)
    else:
        # Refresh product detail keyboard if on product card
        try:
            parts = cart_key.split(":")
            prod_id = int(parts[0])
            var_id = int(parts[1]) if len(parts) > 1 else None
            if not var_id:
                from app.models.wishlist import WishlistItem
                from app.bot.keyboards.inline import get_product_detail_keyboard

                async with get_session_context() as refresh_session:
                    u_res = await refresh_session.execute(
                        select(User).where(User.telegram_id == query.from_user.id)
                    )
                    u = u_res.scalar_one_or_none()
                    is_wish = False
                    if u:
                        w_res = await refresh_session.execute(
                            select(WishlistItem).where(
                                WishlistItem.user_id == u.id,
                                WishlistItem.product_id == prod_id,
                            )
                        )
                        is_wish = w_res.scalar_one_or_none() is not None
                    prod = await refresh_session.get(Product, prod_id)
                    if prod:
                        kb = get_product_detail_keyboard(
                            prod,
                            in_cart_qty=cart.get(str(prod_id), 0),
                            is_wishlisted=is_wish,
                        )
                        await query.message.edit_reply_markup(reply_markup=kb)
        except Exception:
            pass


@router.callback_query(F.data.startswith("cart_del:"))
async def cb_cart_del(query: CallbackQuery, state: FSMContext):
    """Delete item completely from cart"""
    cart_key = query.data.split(":", 1)[1]
    data = await state.get_data()
    cart = data.get("cart", {})
    cart.pop(cart_key, None)
    await state.update_data(cart=cart)
    await query.answer("کالا از سبد خرید حذف شد.")

    items, total_amount = await get_cart_details(
        cart, user_telegram_id=query.from_user.id
    )
    if not items:
        await query.message.edit_text("🛒 سبد خرید شما خالی شد.")
    else:
        currency, usd_rate, eur_rate = await get_user_currency_context(
            query.from_user.id
        )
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
    eur_rate: float = 100000.0,
) -> str:
    lines = ["🛒 <b>پیش‌فاکتور سبد خرید شما:</b>\n━━━━━━━━━━━━━━━━━━━"]
    curr = (currency or "IRT").upper()
    for idx, it in enumerate(items, start=1):
        if curr == "USD":
            u_pr = it["unit_price"] / (usd_rate or 1.0)
            t_pr = it["total_price"] / (usd_rate or 1.0)
            price_sub = f"${u_pr:,.2f}"
            price_tot = f"${t_pr:,.2f} USD"
        elif curr == "EUR":
            u_pr = it["unit_price"] / (eur_rate or 1.0)
            t_pr = it["total_price"] / (eur_rate or 1.0)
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
        lines.append(
            f"💰 <b>مبلغ قابل پرداخت:</b> <b>${val_usd:,.2f} USD</b> ({total_amount:,.0f} تومان)"
        )
    elif curr == "EUR":
        val_eur = total_amount / (eur_rate or 1.0)
        lines.append(
            f"💰 <b>مبلغ قابل پرداخت:</b> <b>€{val_eur:,.2f} EUR</b> ({total_amount:,.0f} تومان)"
        )
    else:
        lines.append(f"💰 <b>مبلغ قابل پرداخت:</b> <b>{total_amount:,.0f} تومان</b>")
    lines.append("\nجهت نهایی‌سازی سفارش، روی دکمه «ثبت سفارش و پرداخت» کلیک کنید.")
    return "\n".join(lines)
