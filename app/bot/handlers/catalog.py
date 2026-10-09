import logging
from aiogram import Router, F
from aiogram.types import (
    CallbackQuery,
    Message,
    FSInputFile,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from aiogram.fsm.context import FSMContext
from aiogram.filters import Command
from sqlalchemy.future import select
from sqlalchemy import desc, or_

import secrets
from app.config import settings
from app.database import get_session_context
from app.models.product import Category, Product, ProductVariation
from app.models.user import User, CustomerType
from app.models.wishlist import WishlistItem
from app.models.order import Order, OrderItem, OrderStatus
from app.models.ticket import (
    Ticket,
    TicketMessage,
    TicketStatus,
    TicketPriority,
    TicketSenderType,
)
from app.services.reporting import send_new_order_alert
from app.services.currency import (
    convert_product_price,
    get_pricing_config,
    get_eur_rate,
)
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


@router.message(Command("catalog"))
@router.message(F.text.in_(["🛍 مشاهده محصولات و خرید", "🛍 کاتالوگ محصولات", "🔍 جستجوی کالا", "❤️ علاقه‌مندی‌ها"]))
async def show_catalog_menu(message: Message):
    """Direct user to the modern Mini App for shopping"""
    from aiogram.types import WebAppInfo
    web_url = settings.clean_webapp_url
    is_https = settings.WEBAPP_URL.strip().startswith("https://")

    btn = (
        InlineKeyboardButton(
            text="📱 ورود به فروشگاه آنلاین (Mini App)",
            web_app=WebAppInfo(url=web_url),
        )
        if is_https
        else InlineKeyboardButton(
            text="📱 ورود به فروشگاه آنلاین",
            url=web_url,
        )
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[btn]])

    text = (
        f"🛍️ <b>فروشگاه و محصولات {settings.STORE_NAME}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"تمامی کاتالوگ، بررسی تنوع، تخفیف‌های ویژه، شمارنده حراجی و لیست علاقه‌مندی‌ها در <b>مینی‌اپ اختصاصی فروشگاه</b> با سرعت و ظاهری مدرن در دسترس شماست ✨\n\n"
        f"👇 برای مشاهده محصولات و ثبت سفارش دکمه زیر را لمس فرمایید:"
    )
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data.in_(["view_categories", "open_catalog"]))
async def cb_view_categories(query: CallbackQuery):
    """Show categories inline with support for both text and photo message contexts"""
    async with get_session_context() as session:
        result = await session.execute(
            select(Category).where(Category.is_active.is_(True))
        )
        categories = result.scalars().all()
        kb = get_categories_keyboard(categories)
        text = "📂 <b>دسته‌بندی‌ها و فیلترهای محصولات فروشگاه:</b>"
        if query.message.photo:
            try:
                await query.message.delete()
            except Exception:
                pass
            await query.message.answer(text, reply_markup=kb, parse_mode="HTML")
        else:
            try:
                await query.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
            except Exception:
                await query.message.answer(text, reply_markup=kb, parse_mode="HTML")
    await query.answer()


@router.callback_query(F.data == "view_brands")
async def cb_view_brands(query: CallbackQuery):
    """Show list of unique brands in store"""
    async with get_session_context() as session:
        result = await session.execute(
            select(Product.brand)
            .where(
                Product.brand.isnot(None),
                Product.brand != "",
                Product.is_active.is_(True),
            )
            .distinct()
        )
        brands = [row[0] for row in result.all() if row[0]]

    if not brands:
        await query.answer("در حال حاضر برندی تعریف نشده است.", show_alert=True)
        return

    kb = get_brands_keyboard(brands)
    await query.message.edit_text(
        "🏷 <b>فیلتر بر اساس برند کالا:</b>\nبرند مورد نظر خود را انتخاب فرمایید:",
        reply_markup=kb,
    )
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
            await query.answer(
                f"محصولی برای برند «{brand_name}» یافت نشد.", show_alert=True
            )
            return

        kb = get_products_keyboard(
            display_prods,
            filter_type="brand",
            filter_val=brand_name,
            page=page,
            has_next=has_next,
        )
        text = f"🏷 محصولات برند <b>«{brand_name}»</b>:\nبرای خرید روی کالا کلیک کنید 👇"
        await query.message.edit_text(text, reply_markup=kb)
    await query.answer()


@router.callback_query(F.data == "view_tags")
async def cb_view_tags(query: CallbackQuery):
    """Show list of unique tags in store"""
    async with get_session_context() as session:
        result = await session.execute(
            select(Product.tags).where(
                Product.tags.isnot(None),
                Product.tags != "",
                Product.is_active.is_(True),
            )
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
    await query.message.edit_text(
        "#️⃣ <b>فیلتر بر اساس برچسب کالا:</b>\nبرچسب مورد نظر خود را انتخاب نمایید:",
        reply_markup=kb,
    )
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
            await query.answer(
                f"محصولی با برچسب #{tag_name} یافت نشد.", show_alert=True
            )
            return

        kb = get_products_keyboard(
            display_prods,
            filter_type="tag",
            filter_val=tag_name,
            page=page,
            has_next=has_next,
        )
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
            await query.answer(
                "در این دسته‌بندی هنوز محصولی ثبت نشده است.", show_alert=True
            )
            return

        kb = get_products_keyboard(
            display_prods,
            filter_type="cat",
            filter_val=str(cat_id),
            page=page,
            has_next=has_next,
        )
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

        kb = get_products_keyboard(
            display_prods,
            filter_type="all",
            filter_val="0",
            page=page,
            has_next=has_next,
        )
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
                    Product.description.like(pattern),
                ),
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
    store_label = settings.STORE_NAME or "فروشگاه"
    msg_text = (
        f"🔍 <b>جستجوی در محصولات {store_label}:</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "لطفاً نام کالا، برند یا مشخصات محصول مورد نظر خود را تایپ و ارسال فرمایید:"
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
        await message.answer(
            f"🔍 موردی برای عبارت <b>«{kw}»</b> یافت نشد.\nمی‌توانید کلمه دیگری را جستجو کنید:"
        )
        await state.set_state(CatalogSearchStates.waiting_for_keyword)
        return

    kb = get_products_keyboard(
        display_prods, filter_type="search", filter_val=kw, page=1, has_next=has_next
    )
    await message.answer(
        f"🔍 نتایج جستجو برای <b>«{kw}»</b> ({len(display_prods)} مورد در این صفحه):",
        reply_markup=kb,
    )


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
            reply_markup=get_categories_keyboard([]),
        )
        return

    kb = get_products_keyboard(
        display_prods, filter_type="search", filter_val=kw, page=1, has_next=has_next
    )
    await message.answer(
        f"🔍 نتایج جستجو برای <b>«{kw}»</b>:\nبرای مشاهده مشخصات روی کالا ضربه بزنید 👇",
        reply_markup=kb,
    )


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

    kb = get_products_keyboard(
        display_prods, filter_type="search", filter_val=kw, page=page, has_next=has_next
    )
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
        u_res = await session.execute(
            select(User).where(User.telegram_id == query.from_user.id)
        )
        user = u_res.scalar_one_or_none()
        currency = user.preferred_currency if user else "IRT"

        usd_rate, _, _ = await get_pricing_config(session)
        eur_rate = await get_eur_rate(session)
        is_cat = getattr(product, "is_catalog", False)
        if is_cat:
            price_section = "💰 <b>قیمت:</b> 📞 <b>استعلام قیمت (تماس / پشتیبانی)</b>"
            stock_status = "📖 <b>ارائه در قالب کاتالوگ فروشگاه</b>"
        elif product.is_variable:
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
            price_section = f"💰 <b>قیمت روز:</b> <b>{price_str}</b>{alt_price}"
        else:
            _, price_str = convert_product_price(product, currency, usd_rate, eur_rate)
            stock_status = (
                f"✅ <b>موجود در انبار</b> ({product.stock_quantity} عدد)"
                if product.stock_quantity > 0
                else "❌ <b>اتمام موجودی (ناموجود)</b>"
            )
            alt_price = (
                f" ({product.current_price_irr:,.0f} تومان)"
                if currency != "IRT"
                else ""
            )
            price_section = f"💰 <b>قیمت روز:</b> <b>{price_str}</b>{alt_price}"

        if user and user.is_visitor:
            eff_price = product.get_effective_price(is_visitor=True)
            if eff_price < product.current_price_irr:
                price_section += (
                    f"\n🤝 <b>قیمت اختصاصی ویزیتور:</b> <b>{eff_price:,.0f} تومان</b>"
                )
        elif user and user.is_wholesale:
            eff_price = product.get_effective_price(is_wholesale=True)
            if eff_price < product.current_price_irr:
                price_section += (
                    f"\n🏢 <b>قیمت عمده‌فروشی:</b> <b>{eff_price:,.0f} تومان</b>"
                )
        brand_info = f"\n🏷 <b>برند:</b> {product.brand}" if product.brand else ""
        tags_info = f"\n#️⃣ <b>برچسب‌ها:</b> {product.tags}" if product.tags else ""
        desc_info = (
            f"\n\n📝 <b>توضیحات:</b>\n{product.description}"
            if product.description
            else ""
        )

        caption = (
            f"🛍 <b>{product.title}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"{price_section}"
            f"{brand_info}{tags_info}\n"
            f"📦 <b>وضعیت:</b> {stock_status}"
            f"{desc_info}\n"
            f"━━━━━━━━━━━━━━━━━━━"
        )

        is_wishlisted = False
        if user:
            w_res = await session.execute(
                select(WishlistItem).where(
                    WishlistItem.user_id == user.id,
                    WishlistItem.product_id == product.id,
                )
            )
            is_wishlisted = w_res.scalar_one_or_none() is not None

        kb = get_product_detail_keyboard(
            product, in_cart_qty=in_cart_qty, is_wishlisted=is_wishlisted
        )

        # If product has image, send photo; else edit text
        if product.image_url:
            try:
                # If image_url is a local path
                photo = (
                    FSInputFile(product.image_url)
                    if not product.image_url.startswith("http")
                    else product.image_url
                )
                await query.message.answer_photo(
                    photo=photo, caption=caption, reply_markup=kb
                )
                await query.message.delete()
            except Exception as e:
                logger.warning(f"Failed to send product photo: {e}")
                await query.message.edit_text(caption, reply_markup=kb)
        else:
            await query.message.edit_text(caption, reply_markup=kb)

    await query.answer()


@router.callback_query(F.data.startswith("inquire_prod:"))
@router.callback_query(F.data.startswith("inquire_var:"))
async def cb_handle_catalog_inquiry(query: CallbackQuery):
    """Processes catalog price inquiries: creates an Order with INQUIRY status,
    opens a Ticket for user-admin chat/pricing follow-up, and notifies supergroup."""
    parts = query.data.split(":")
    is_var = parts[0] == "inquire_var"
    prod_id = int(parts[1])
    var_id = int(parts[2]) if is_var and len(parts) > 2 else None

    async with get_session_context() as session:
        product = await session.get(Product, prod_id)
        if not product or not product.is_active:
            await query.answer("کالای مورد نظر در دسترس نیست.", show_alert=True)
            return

        variation = await session.get(ProductVariation, var_id) if var_id else None
        var_title = variation.title if variation else None
        item_display = f"{product.title} ({var_title})" if var_title else product.title

        # Ensure user exists in database
        u_res = await session.execute(
            select(User).where(User.telegram_id == query.from_user.id)
        )
        user = u_res.scalar_one_or_none()
        if not user:
            user = User(
                telegram_id=query.from_user.id,
                username=query.from_user.username,
                full_name=query.from_user.full_name or query.from_user.first_name,
            )
            session.add(user)
            await session.flush()

        # Generate unique inquiry order number
        order_num = f"INQ-{secrets.token_hex(3).upper()}"

        # Create Order with INQUIRY status
        order = Order(
            order_number=order_num,
            user_id=user.id,
            status=OrderStatus.INQUIRY.value,
            total_amount_irr=0,
            items_total_irr=0,
            shipping_full_name=user.full_name or query.from_user.full_name,
            shipping_phone=user.phone_number,
            customer_notes=f"استعلام قیمت برای: {item_display}",
        )
        session.add(order)
        await session.flush()

        # Create OrderItem
        order_item = OrderItem(
            order_id=order.id,
            product_id=product.id,
            variation_id=var_id if variation else None,
            product_title=product.title,
            variation_title=var_title,
            quantity=1,
            unit_price_irr=0,
            total_price_irr=0,
        )
        session.add(order_item)

        # Create linked Support Ticket
        ticket = Ticket(
            user_id=user.id,
            subject=f"استعلام قیمت سفارش #{order_num} - {item_display}",
            status=TicketStatus.OPEN.value,
            priority=TicketPriority.HIGH.value,
        )
        session.add(ticket)
        await session.flush()

        ticket_msg = TicketMessage(
            ticket_id=ticket.id,
            sender_type=TicketSenderType.USER.value,
            message=f"سلام، من درخواست استعلام قیمت و هماهنگی خرید برای محصول «{item_display}» (شماره استعلام: #{order_num}) را دارم. لطفاً قیمت و شرایط تحویل را بفرمایید.",
        )
        session.add(ticket_msg)
        await session.commit()

        # Send alert to Admin Supergroup
        try:
            from app.bot.bot_instance import bot

            await send_new_order_alert(bot, session, order.id)
        except Exception as e:
            logger.warning(f"Failed to send inquiry alert to supergroup: {e}")

        # Send confirmation message to customer
        confirm_text = (
            f"✅ <b>درخواست استعلام قیمت شما با موفقیت ثبت شد!</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"🔖 <b>شماره پیگیری:</b> <code>#{order_num}</code>\n"
            f"🛍 <b>کالای درخواستی:</b> <b>{item_display}</b>\n"
            f"🎫 <b>تیکت پشتیبانی:</b> #{ticket.id}\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"کارشناسان ما درخواست شما را بررسی کرده و به‌زودی قیمت نهایی، موجودی و روش‌های تحویل را از طریق تیکت و پیام در همین ربات به اطلاع شما می‌رسانند."
        )

        from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

        confirm_kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="📦 مشاهده سفارش‌های من", callback_data="my_orders"
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="📂 بازگشت به کاتالوگ", callback_data="view_categories"
                    )
                ],
            ]
        )

        await query.message.answer(confirm_text, reply_markup=confirm_kb)
        await query.answer(
            "درخواست استعلام قیمت با موفقیت ثبت گردید. ✅", show_alert=True
        )


@router.callback_query(F.data.startswith("wish_toggle:"))
async def cb_toggle_wishlist(query: CallbackQuery, state: FSMContext):
    """Toggle a product in customer's wishlist from bot"""
    prod_id = int(query.data.split(":")[1])
    async with get_session_context() as session:
        product = await session.get(Product, prod_id)
        if not product or not product.is_active:
            await query.answer("کالای مورد نظر یافت نشد.", show_alert=True)
            return

        u_res = await session.execute(
            select(User).where(User.telegram_id == query.from_user.id)
        )
        user = u_res.scalar_one_or_none()
        if not user:
            user = User(
                telegram_id=query.from_user.id,
                full_name=query.from_user.full_name,
                username=query.from_user.username,
                customer_type=CustomerType.RETAIL.value,
            )
            session.add(user)
            await session.flush()

        w_res = await session.execute(
            select(WishlistItem).where(
                WishlistItem.user_id == user.id, WishlistItem.product_id == prod_id
            )
        )
        existing = w_res.scalar_one_or_none()
        if existing:
            await session.delete(existing)
            await session.commit()
            is_wishlisted = False
            toast_text = f"💔 «{product.title}» از علاقه‌مندی‌ها حذف شد."
        else:
            new_item = WishlistItem(user_id=user.id, product_id=prod_id)
            session.add(new_item)
            await session.commit()
            is_wishlisted = True
            toast_text = f"❤️ «{product.title}» به علاقه‌مندی‌ها افزوده شد."

        data = await state.get_data()
        cart = data.get("cart", {})
        in_cart_qty = cart.get(str(prod_id), 0)

        kb = get_product_detail_keyboard(
            product, in_cart_qty=in_cart_qty, is_wishlisted=is_wishlisted
        )
        try:
            await query.message.edit_reply_markup(reply_markup=kb)
        except Exception:
            pass

        await query.answer(toast_text)


@router.message(F.text == "❤️ علاقه‌مندی‌ها")
@router.message(Command("wishlist"))
async def show_wishlist(message: Message):
    """Display user's wishlisted items with quick action buttons"""
    async with get_session_context() as session:
        u_res = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = u_res.scalar_one_or_none()
        if not user:
            await message.answer(
                "🤍 <b>لیست علاقه‌مندی‌های شما خالی است.</b>\n\n"
                "با انتخاب دکمه «❤️ افزودن به علاقه‌مندی‌ها» در زیر هر کالا، کالاهای دلخواه خود را ذخیره کنید.",
                parse_mode="HTML",
            )
            return

        w_res = await session.execute(
            select(Product)
            .join(WishlistItem, WishlistItem.product_id == Product.id)
            .where(WishlistItem.user_id == user.id, Product.is_active.is_(True))
            .order_by(WishlistItem.created_at.desc())
        )
        products = w_res.scalars().all()

        if not products:
            await message.answer(
                "🤍 <b>لیست علاقه‌مندی‌های شما خالی است.</b>\n\n"
                "با کلیک روی «❤️ افزودن به علاقه‌مندی‌ها» هنگام مشاهده هر کالا در کاتالوگ، می‌توانید آن را به این لیست اضافه نمایید.",
                parse_mode="HTML",
            )
            return

        buttons = []
        for p in products:
            price_text = (
                f"{p.current_price_irr:,.0f} تومان"
                if not getattr(p, "is_catalog", False)
                else "استعلامی"
            )
            btn_text = f"❤️ {p.title} ({price_text})"
            buttons.append(
                [InlineKeyboardButton(text=btn_text, callback_data=f"prod:{p.id}")]
            )

        buttons.append(
            [
                InlineKeyboardButton(
                    text="🛍 کاتالوگ محصولات", callback_data="view_categories"
                ),
                InlineKeyboardButton(text="🛒 سبد خرید", callback_data="view_cart"),
            ]
        )
        kb = InlineKeyboardMarkup(inline_keyboard=buttons)

        await message.answer(
            f"❤️ <b>لیست علاقه‌مندی‌های شما ({len(products)} مورد):</b>\n\n"
            "برای مشاهده جزئیات، مدل‌ها یا خرید روی هر کالا بزنید:",
            reply_markup=kb,
            parse_mode="HTML",
        )
