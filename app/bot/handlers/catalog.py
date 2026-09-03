import logging
from aiogram import Router, F
from aiogram.types import CallbackQuery, Message, FSInputFile
from aiogram.fsm.context import FSMContext
from sqlalchemy.future import select
from sqlalchemy import desc

from app.database import get_session_context
from app.models.product import Category, Product
from app.bot.keyboards.inline import (
    get_categories_keyboard,
    get_products_keyboard,
    get_product_detail_keyboard,
)

logger = logging.getLogger("store_bot.catalog")
router = Router(name="catalog_router")

PAGE_SIZE = 6

@router.message(F.text == "🛍 مشاهده محصولات و خرید")
async def show_catalog_menu(message: Message):
    """Show categories on menu click"""
    async with get_session_context() as session:
        result = await session.execute(select(Category).where(Category.is_active.is_(True)))
        categories = result.scalars().all()
        kb = get_categories_keyboard(categories)
        await message.answer("📂 <b>دسته‌بندی‌های محصولات فروشگاه:</b>", reply_markup=kb)

@router.callback_query(F.data == "view_categories")
async def cb_view_categories(query: CallbackQuery):
    """Show categories inline"""
    async with get_session_context() as session:
        result = await session.execute(select(Category).where(Category.is_active.is_(True)))
        categories = result.scalars().all()
        kb = get_categories_keyboard(categories)
        await query.message.edit_text("📂 <b>دسته‌بندی‌های محصولات فروشگاه:</b>", reply_markup=kb)
    await query.answer()

@router.callback_query(F.data.startswith("cat:"))
async def cb_show_category_products(query: CallbackQuery):
    """Show products for a specific category with pagination: cat:<cat_id>:<page>"""
    parts = query.data.split(":")
    cat_id = int(parts[1])
    page = int(parts[2]) if len(parts) > 2 else 1
    offset = (page - 1) * PAGE_SIZE

    async with get_session_context() as session:
        category = await session.get(Category, cat_id)
        cat_name = category.name if category else "محصولات"

        query_prods = (
            select(Product)
            .where(Product.category_id == cat_id, Product.is_active.is_(True))
            .order_by(desc(Product.id))
            .offset(offset)
            .limit(PAGE_SIZE + 1)
        )
        res = await session.execute(query_prods)
        prods = res.scalars().all()

        has_next = len(prods) > PAGE_SIZE
        display_prods = prods[:PAGE_SIZE]

        if not display_prods:
            await query.answer("در این دسته‌بندی هنوز محصولی ثبت نشده است.", show_alert=True)
            return

        kb = get_products_keyboard(display_prods, cat_id=cat_id, page=page, has_next=has_next)
        text = f"📂 محصولات دسته‌بندی <b>«{cat_name}»</b>:\nبرای مشاهده مشخصات و خرید روی محصول کلیک کنید 👇"
        await query.message.edit_text(text, reply_markup=kb)
    await query.answer()

@router.callback_query(F.data.startswith("all_prods:"))
async def cb_show_all_products(query: CallbackQuery):
    """Show all products with pagination: all_prods:<page>"""
    page = int(query.data.split(":")[1])
    offset = (page - 1) * PAGE_SIZE

    async with get_session_context() as session:
        query_prods = (
            select(Product)
            .where(Product.is_active.is_(True))
            .order_by(desc(Product.id))
            .offset(offset)
            .limit(PAGE_SIZE + 1)
        )
        res = await session.execute(query_prods)
        prods = res.scalars().all()

        has_next = len(prods) > PAGE_SIZE
        display_prods = prods[:PAGE_SIZE]

        if not display_prods:
            await query.answer("هیچ محصول فعالی در فروشگاه یافت نشد.", show_alert=True)
            return

        kb = get_products_keyboard(display_prods, cat_id=0, page=page, has_next=has_next)
        text = "🔍 <b>لیست تمامی محصولات فروشگاه:</b>\nبرای مشاهده توضیحات و خرید روی کالا کلیک کنید 👇"
        await query.message.edit_text(text, reply_markup=kb)
    await query.answer()

@router.callback_query(F.data.startswith("prod:"))
async def cb_product_detail(query: CallbackQuery, state: FSMContext):
    """Show full product card with image and buy button"""
    prod_id = int(query.data.split(":")[1])

    # Check cart quantity for this user
    data = await state.get_data()
    cart = data.get("cart", {})
    in_cart_qty = cart.get(str(prod_id), 0)

    async with get_session_context() as session:
        product = await session.get(Product, prod_id)
        if not product or not product.is_active:
            await query.answer("متاسفانه این کالا در دسترس نیست.", show_alert=True)
            return

        stock_status = (
            f"✅ <b>موجود در انبار</b> ({product.stock_quantity} عدد)"
            if product.stock_quantity > 0
            else "❌ <b>اتمام موجودی (ناموجود)</b>"
        )

        usd_info = f"\n💵 قیمت دلاری مبنا: ${product.base_price_usd:,.2f}" if product.base_price_usd else ""
        desc_info = f"\n\n📝 <b>توضیحات:</b>\n{product.description}" if product.description else ""

        caption = (
            f"🛍 <b>{product.title}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"💰 <b>قیمت روز:</b> <b>{product.current_price_irr:,.0f} تومان</b>{usd_info}\n"
            f"📦 <b>وضعیت انبار:</b> {stock_status}"
            f"{desc_info}\n"
            f"━━━━━━━━━━━━━━━━━━━"
        )

        kb = get_product_detail_keyboard(product, in_cart_qty=in_cart_qty)

        # If product has image, send photo; else edit text
        if product.image_url:
            try:
                # If image_url is a local path
                photo = FSInputFile(product.image_url) if not product.image_url.startswith("http") else product.image_url
                await query.message.answer_photo(photo=photo, caption=caption, reply_markup=kb)
                await query.message.delete()
            except Exception as e:
                logger.warning(f"Failed to send product photo: {e}")
                await query.message.edit_text(caption, reply_markup=kb)
        else:
            await query.message.edit_text(caption, reply_markup=kb)

    await query.answer()
