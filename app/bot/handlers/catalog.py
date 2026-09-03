import logging
from aiogram import Router, F
from aiogram.types import CallbackQuery, Message, FSInputFile
from aiogram.fsm.context import FSMContext
from aiogram.filters import Command
from sqlalchemy.future import select
from sqlalchemy import desc, or_

from app.database import get_session_context
from app.models.product import Category, Product
from app.models.user import User
from app.services.currency import convert_product_price, get_pricing_config, get_eur_rate
from app.bot.states import CatalogSearchStates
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

@router.message(F.text.in_(["🛍 مشاهده محصولات و خرید", "🛍 کاتالوگ محصولات"]))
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

async def execute_product_search(keyword: str, page: int = 1):
    """Query products matching keyword in title, brand, tags, or description"""
    offset = (page - 1) * PAGE_SIZE
    async with get_session_context() as session:
        pattern = f"%{keyword}%"
        query_prods = (
            select(Product)
            .where(
                Product.is_active.is_(True),
                or_(
                    Product.title.like(pattern),
                    Product.brand.like(pattern),
                    Product.tags.like(pattern),
                    Product.description.like(pattern)
                )
            )
            .order_by(desc(Product.id))
            .offset(offset)
            .limit(PAGE_SIZE + 1)
        )
        res = await session.execute(query_prods)
        prods = res.scalars().all()

        has_next = len(prods) > PAGE_SIZE
        display_prods = prods[:PAGE_SIZE]
        return display_prods, has_next

@router.message(F.text == "🔍 جستجوی کالا")
@router.callback_query(F.data == "start_search")
async def start_search_flow(event: Message | CallbackQuery, state: FSMContext):
    """Prompt user for search keyword"""
    await state.set_state(CatalogSearchStates.waiting_for_keyword)
    msg_text = (
        "🔍 <b>جستجوی در محصولات maneli.pet:</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "لطفاً نام محصول، برند (مانند <b>رویال کنین، رفلکس، جوزرا، جیم‌کت یا شایر</b>) یا نوع محصول (مثل غذای خشک، کنسرو، خاک گربه، تشویقی) را تایپ و ارسال کنید:"
    )
    if isinstance(event, CallbackQuery):
        await event.message.answer(msg_text)
        await event.answer()
    else:
        await event.answer(msg_text)

@router.message(Command("search"))
async def cmd_search_shortcut(message: Message, state: FSMContext):
    """Direct search command: /search <keyword>"""
    args = message.text.split(maxsplit=1)
    if len(args) < 2 or not args[1].strip():
        await start_search_flow(message, state)
        return

    kw = args[1].strip()
    display_prods, has_next = await execute_product_search(kw, page=1)

    if not display_prods:
        await message.answer(f"🔍 موردی برای عبارت <b>«{kw}»</b> یافت نشد.\nمی‌توانید کلمه دیگری را جستجو کنید:")
        await state.set_state(CatalogSearchStates.waiting_for_keyword)
        return

    kb = get_products_keyboard(display_prods, filter_type="search", filter_val=kw, page=1, has_next=has_next)
    await message.answer(f"🔍 نتایج جستجو برای <b>«{kw}»</b> ({len(display_prods)} مورد در این صفحه):", reply_markup=kb)

@router.message(CatalogSearchStates.waiting_for_keyword)
async def process_search_keyword(message: Message, state: FSMContext):
    """Handle keyword input from customer"""
    kw = message.text.strip()
    if len(kw) < 2:
        await message.answer("لطفاً عبارتی حداقل ۲ حرفی برای جستجو وارد فرمایید:")
        return

    await state.clear()
    display_prods, has_next = await execute_product_search(kw, page=1)

    if not display_prods:
        await message.answer(
            f"🔍 هیچ کالایی با مشخصه <b>«{kw}»</b> یافت نشد.\n\n"
            "می‌توانید از منوی زیر دسته‌بندی‌ها را مشاهده فرمایید یا عبارت دیگری را جستجو کنید:",
            reply_markup=get_categories_keyboard([])
        )
        return

    kb = get_products_keyboard(display_prods, filter_type="search", filter_val=kw, page=1, has_next=has_next)
    await message.answer(f"🔍 نتایج جستجو برای <b>«{kw}»</b>:\nبرای مشاهده مشخصات روی کالا ضربه بزنید 👇", reply_markup=kb)

@router.callback_query(F.data.startswith("search:"))
async def cb_search_pagination(query: CallbackQuery):
    """Handle pagination for search results: search:<keyword>:<page>"""
    parts = query.data.split(":")
    kw = parts[1]
    page = int(parts[2]) if len(parts) > 2 else 1

    display_prods, has_next = await execute_product_search(kw, page=page)
    if not display_prods:
        await query.answer("صفحه دیگری یافت نشد.", show_alert=True)
        return

    kb = get_products_keyboard(display_prods, filter_type="search", filter_val=kw, page=page, has_next=has_next)
    text = f"🔍 نتایج جستجو برای <b>«{kw}»</b> (صفحه {page}):\nبرای خرید روی کالا کلیک کنید 👇"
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

        # Get user currency
        u_res = await session.execute(select(User).where(User.telegram_id == query.from_user.id))
        user = u_res.scalar_one_or_none()
        currency = user.preferred_currency if user else "IRT"

        usd_rate, _, _ = await get_pricing_config(session)
        eur_rate = await get_eur_rate(session)
        if product.is_variable:
            min_p = product.min_price_irr
            max_p = product.max_price_irr
            if min_p == max_p or max_p == 0:
                price_str = f"{min_p:,.0f} تومان"
            else:
                price_str = f"از {min_p:,.0f} تا {max_p:,.0f} تومان"
            total_stk = product.total_stock
            stock_status = (
                f"✅ <b>موجود در انبار</b> ({total_stk} عدد در {len(product.variations)} تنوع/وزن)"
                if total_stk > 0
                else "❌ <b>اتمام موجودی</b>"
            )
            alt_price = ""
        else:
            _, price_str = convert_product_price(product, currency, usd_rate, eur_rate)
            stock_status = (
                f"✅ <b>موجود در انبار</b> ({product.stock_quantity} عدد)"
                if product.stock_quantity > 0
                else "❌ <b>اتمام موجودی (ناموجود)</b>"
            )
            alt_price = f" ({product.current_price_irr:,.0f} تومان)" if currency != "IRT" else (f"\n💵 مبنا: ${product.base_price_usd:,.2f}" if product.base_price_usd else "")
        brand_info = f"\n🏷 <b>برند:</b> {product.brand}" if product.brand else ""
        tags_info = f"\n#️⃣ <b>برچسب‌ها:</b> {product.tags}" if product.tags else ""
        desc_info = f"\n\n📝 <b>توضیحات:</b>\n{product.description}" if product.description else ""

        caption = (
            f"🛍 <b>{product.title}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"💰 <b>قیمت روز:</b> <b>{price_str}</b>{alt_price}"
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
