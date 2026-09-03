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
    get_brands_keyboard,
    get_tags_keyboard,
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
        await message.answer("📂 <b>دسته‌بندی‌ها و فیلترهای محصولات فروشگاه:</b>", reply_markup=kb)

@router.callback_query(F.data == "view_categories")
async def cb_view_categories(query: CallbackQuery):
    """Show categories inline"""
    async with get_session_context() as session:
        result = await session.execute(select(Category).where(Category.is_active.is_(True)))
        categories = result.scalars().all()
        kb = get_categories_keyboard(categories)
        await query.message.edit_text("📂 <b>دسته‌بندی‌ها و فیلترهای محصولات:</b>", reply_markup=kb)
    await query.answer()

@router.callback_query(F.data == "view_brands")
async def cb_view_brands(query: CallbackQuery):
    """Show list of unique brands in store"""
    async with get_session_context() as session:
        result = await session.execute(
            select(Product.brand)
            .where(Product.brand.isnot(None), Product.brand != "", Product.is_active.is_(True))
            .distinct()
        )
        brands = [row[0] for row in result.all() if row[0]]

    if not brands:
        await query.answer("در حال حاضر برندی تعریف نشده است.", show_alert=True)
        return

    kb = get_brands_keyboard(brands)
    await query.message.edit_text("🏷 <b>فیلتر بر اساس برند کالا:</b>\nبرند مورد نظر خود را انتخاب فرمایید:", reply_markup=kb)
    await query.answer()

@router.callback_query(F.data.startswith("brand:"))
async def cb_show_brand_products(query: CallbackQuery):
    """Show products filtered by brand: brand:<brand_name>:<page>"""
    parts = query.data.split(":")
    brand_name = parts[1]
    page = int(parts[2]) if len(parts) > 2 else 1
    offset = (page - 1) * PAGE_SIZE

    async with get_session_context() as session:
        query_prods = (
            select(Product)
            .where(Product.brand == brand_name, Product.is_active.is_(True))
            .order_by(desc(Product.id))
            .offset(offset)
            .limit(PAGE_SIZE + 1)
        )
        res = await session.execute(query_prods)
        prods = res.scalars().all()

        has_next = len(prods) > PAGE_SIZE
        display_prods = prods[:PAGE_SIZE]

        if not display_prods:
            await query.answer(f"محصولی برای برند «{brand_name}» یافت نشد.", show_alert=True)
            return

        kb = get_products_keyboard(display_prods, filter_type="brand", filter_val=brand_name, page=page, has_next=has_next)
        text = f"🏷 محصولات برند <b>«{brand_name}»</b>:\nبرای خرید روی کالا کلیک کنید 👇"
        await query.message.edit_text(text, reply_markup=kb)
    await query.answer()

@router.callback_query(F.data == "view_tags")
async def cb_view_tags(query: CallbackQuery):
    """Show list of unique tags in store"""
    async with get_session_context() as session:
        result = await session.execute(
            select(Product.tags)
            .where(Product.tags.isnot(None), Product.tags != "", Product.is_active.is_(True))
        )
        all_raw = result.scalars().all()

    # Flatten and deduplicate
    tags_set = set()
    for raw in all_raw:
        if raw:
            for item in raw.split(","):
                clean = item.strip()
                if clean:
                    tags_set.add(clean)

    tags = sorted(list(tags_set))
    if not tags:
        await query.answer("در حال حاضر برچسبی تعریف نشده است.", show_alert=True)
        return

    kb = get_tags_keyboard(tags)
    await query.message.edit_text("#️⃣ <b>فیلتر بر اساس برچسب کالا:</b>\nبرچسب مورد نظر خود را انتخاب نمایید:", reply_markup=kb)
    await query.answer()

@router.callback_query(F.data.startswith("tag:"))
async def cb_show_tag_products(query: CallbackQuery):
    """Show products filtered by tag: tag:<tag_name>:<page>"""
    parts = query.data.split(":")
    tag_name = parts[1]
    page = int(parts[2]) if len(parts) > 2 else 1
    offset = (page - 1) * PAGE_SIZE

    async with get_session_context() as session:
        query_prods = (
            select(Product)
            .where(Product.tags.like(f"%{tag_name}%"), Product.is_active.is_(True))
            .order_by(desc(Product.id))
            .offset(offset)
            .limit(PAGE_SIZE + 1)
        )
        res = await session.execute(query_prods)
        prods = res.scalars().all()

        has_next = len(prods) > PAGE_SIZE
        display_prods = prods[:PAGE_SIZE]

        if not display_prods:
            await query.answer(f"محصولی با برچسب #{tag_name} یافت نشد.", show_alert=True)
            return

        kb = get_products_keyboard(display_prods, filter_type="tag", filter_val=tag_name, page=page, has_next=has_next)
        text = f"#️⃣ محصولات دارای برچسب <b>#{tag_name}</b>:\nبرای مشاهده روی کالا ضربه بزنید 👇"
        await query.message.edit_text(text, reply_markup=kb)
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

        kb = get_products_keyboard(display_prods, filter_type="cat", filter_val=str(cat_id), page=page, has_next=has_next)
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

        kb = get_products_keyboard(display_prods, filter_type="all", filter_val="0", page=page, has_next=has_next)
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
        brand_info = f"\n🏷 <b>برند:</b> {product.brand}" if product.brand else ""
        tags_info = f"\n#️⃣ <b>برچسب‌ها:</b> {product.tags}" if product.tags else ""
        desc_info = f"\n\n📝 <b>توضیحات:</b>\n{product.description}" if product.description else ""

        caption = (
            f"🛍 <b>{product.title}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"💰 <b>قیمت روز:</b> <b>{product.current_price_irr:,.0f} تومان</b>{usd_info}"
            f"{brand_info}{tags_info}\n"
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
