import logging
from aiogram import Router, F
from aiogram.types import CallbackQuery, Message, FSInputFile
from aiogram.fsm.context import FSMContext
from aiogram.filters import Command
from sqlalchemy.future import select
from sqlalchemy import desc, or_

import secrets
from app.database import get_session_context
from app.models.product import Category, Product, ProductVariation
from app.models.user import User
from app.models.order import Order, OrderItem, OrderStatus
from app.models.ticket import Ticket, TicketMessage, TicketStatus, TicketPriority, TicketSenderType
from app.services.reporting import send_new_order_alert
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

@router.message(Command("catalog"))
@router.message(F.text.in_(["🛍 Product Catalog", "🛍 Catalog", "🔍 Search Products", "❤️ Wishlist", "🛍 مشاهده محصولات و خرید", "🛍 کاتالوگ محصولات", "🔍 جستجوی کالا", "❤️ علاقه‌مندی‌ها"]))
async def show_catalog_menu(message: Message):
    """Direct user to the modern Mini App for shopping"""
    from aiogram.types import WebAppInfo
    web_url = settings.clean_webapp_url
    is_https = settings.WEBAPP_URL.strip().startswith("https://")

    btn = (
        InlineKeyboardButton(
            text="📱 Open Store (Mini App)",
            web_app=WebAppInfo(url=web_url),
        )
        if is_https
        else InlineKeyboardButton(
            text="📱 Open Store",
            url=web_url,
        )
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[btn]])

    text = (
        f"🛍️ <b>{settings.STORE_NAME} Store Catalog</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"Explore our full catalog, variations, flash sales, launch countdowns, and wishlist directly in our high-speed <b>Telegram Mini App</b> ✨\n\n"
        f"👇 Tap below to start shopping:"
    )
    await message.answer(text, reply_markup=kb, parse_mode="HTML")

@router.callback_query(F.data == "view_categories")
async def cb_view_categories(query: CallbackQuery):
    """Show categories inline"""
    async with get_session_context() as session:
        result = await session.execute(select(Category).where(Category.is_active.is_(True)))
        categories = result.scalars().all()
        kb = get_categories_keyboard(categories)
        await query.message.edit_text("📂 <b>Product Categories & Filters:</b>", reply_markup=kb)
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
        await query.answer("No brands found currently.", show_alert=True)
        return

    kb = get_brands_keyboard(brands)
    await query.message.edit_text("🏷 <b>Filter by Brand:</b>\nSelect a brand to view products:", reply_markup=kb)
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
            await query.answer(f"No products found for brand '{brand_name}'.", show_alert=True)
            return

        kb = get_products_keyboard(display_prods, filter_type="brand", filter_val=brand_name, page=page, has_next=has_next)
        text = f"🏷 Products by <b>{brand_name}</b>:\nSelect an item to view details & purchase 👇"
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
        await query.answer("No tags found currently.", show_alert=True)
        return

    kb = get_tags_keyboard(tags)
    await query.message.edit_text("#️⃣ <b>Filter by Tag:</b>\nSelect a tag to view products:", reply_markup=kb)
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
            await query.answer(f"No products found with tag #{tag_name}.", show_alert=True)
            return

        kb = get_products_keyboard(display_prods, filter_type="tag", filter_val=tag_name, page=page, has_next=has_next)
        text = f"#️⃣ Products tagged <b>#{tag_name}</b>:\nSelect an item to view details 👇"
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
        cat_name = category.name if category else "Products"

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
            await query.answer("No products found in this category yet.", show_alert=True)
            return

        kb = get_products_keyboard(display_prods, filter_type="cat", filter_val=str(cat_id), page=page, has_next=has_next)
        text = f"📂 Products in <b>{cat_name}</b>:\nSelect an item to view details 👇"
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
            await query.answer("No active products found in the store.", show_alert=True)
            return

        kb = get_products_keyboard(display_prods, filter_type="all", filter_val="0", page=page, has_next=has_next)
        text = "🔍 <b>All Store Products:</b>\nSelect an item to view details 👇"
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

@router.message(F.text.in_(["🔍 Search Products", "🔍 Search"]))
@router.callback_query(F.data == "start_search")
async def start_search_flow(event: Message | CallbackQuery, state: FSMContext):
    """Prompt user for search keyword"""
    await state.set_state(CatalogSearchStates.waiting_for_keyword)
    msg_text = (
        "🔍 <b>Search Catalog:</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "Type any product name, brand, or tag to search our catalog:"
    )
    if isinstance(event, CallbackQuery):
        await event.message.answer(msg_text, parse_mode="HTML")
        await event.answer()
    else:
        await event.answer(msg_text, parse_mode="HTML")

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
        await message.answer(f"🔍 No products found matching: <b>\"{kw}\"</b>.\nPlease try another search keyword:", parse_mode="HTML")
        await state.set_state(CatalogSearchStates.waiting_for_keyword)
        return

    kb = get_products_keyboard(display_prods, filter_type="search", filter_val=kw, page=1, has_next=has_next)
    await message.answer(f"🔍 Search results for <b>\"{kw}\"</b> ({len(display_prods)} on this page):", reply_markup=kb, parse_mode="HTML")

@router.message(CatalogSearchStates.waiting_for_keyword)
async def process_search_keyword(message: Message, state: FSMContext):
    """Handle keyword input from customer"""
    kw = (message.text or "").strip()
    from app.bot.handlers.checkout import MAIN_MENU_ESCAPE_TEXTS
    if kw.startswith("/") or kw in MAIN_MENU_ESCAPE_TEXTS or kw.lower() in ["cancel", "exit", "stop"]:
        await state.set_state(None)
        return

    if len(kw) < 2:
        await message.answer("Please enter at least 2 characters to search (or /cancel to return):")
        return

    await state.clear()
    display_prods, has_next = await execute_product_search(kw, page=1)

    if not display_prods:
        await message.answer(
            f"🔍 No items found matching <b>\"{kw}\"</b>.\n\n"
            "Browse our categories below or try different keywords:",
            reply_markup=get_categories_keyboard([]),
            parse_mode="HTML"
        )
        return

    kb = get_products_keyboard(display_prods, filter_type="search", filter_val=kw, page=1, has_next=has_next)
    await message.answer(f"🔍 Search results for <b>\"{kw}\"</b>:\nTap below to view product details 👇", reply_markup=kb, parse_mode="HTML")

@router.callback_query(F.data.startswith("search:"))
async def cb_search_pagination(query: CallbackQuery):
    """Handle pagination for search results: search:<keyword>:<page>"""
    parts = query.data.split(":")
    kw = parts[1]
    page = int(parts[2]) if len(parts) > 2 else 1

    display_prods, has_next = await execute_product_search(kw, page=page)
    if not display_prods:
        await query.answer("No more pages available.", show_alert=True)
        return

    kb = get_products_keyboard(display_prods, filter_type="search", filter_val=kw, page=page, has_next=has_next)
    text = f"🔍 Search results for <b>\"{kw}\"</b> (Page {page}):\nTap any product to view details 👇"
    await query.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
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
            await query.answer("This product is currently unavailable.", show_alert=True)
            return

        # Get user currency
        u_res = await session.execute(select(User).where(User.telegram_id == query.from_user.id))
        user = u_res.scalar_one_or_none()
        currency = user.preferred_currency if user else "USD"

        is_cat = getattr(product, "is_catalog", False)
        if is_cat:
            price_section = "💰 <b>Price:</b> 📞 <b>Price Inquiry / On Request</b>"
            stock_status = "📖 <b>Catalog Mode (Inquire for Availability & Price)</b>"
        else:
            price_str = product.formatted_price_usd if currency == "USD" else product.formatted_price_eur
            alt_price = f" ({product.formatted_price_eur})" if currency == "USD" else f" ({product.formatted_price_usd})"
            price_section = f"💰 <b>Price:</b> <b>{price_str}</b>{alt_price}"

            stock_count = product.stock_quantity or 0
            stock_status = (
                f"✅ <b>In Stock</b> ({stock_count} units ready to ship)"
                if stock_count > 0
                else "❌ <b>Out of Stock</b>"
            )

        brand_info = f"\n🏷 <b>Brand:</b> {product.brand}" if product.brand else ""
        tags_info = f"\n#️⃣ <b>Tags:</b> {product.tags}" if product.tags else ""
        desc_info = f"\n\n📝 <b>Description:</b>\n{product.description}" if product.description else ""

        caption = (
            f"🛍 <b>{product.title}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"{price_section}"
            f"{brand_info}{tags_info}\n"
            f"📦 <b>Availability:</b> {stock_status}"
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
            await query.answer("Product is currently unavailable.", show_alert=True)
            return

        variation = await session.get(ProductVariation, var_id) if var_id else None
        var_title = variation.title if variation else None
        item_display = f"{product.title} ({var_title})" if var_title else product.title

        # Ensure user exists in database
        u_res = await session.execute(select(User).where(User.telegram_id == query.from_user.id))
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
            customer_notes=f"Price inquiry for: {item_display}"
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
            total_price_irr=0
        )
        session.add(order_item)

        # Create linked Support Ticket
        ticket = Ticket(
            user_id=user.id,
            subject=f"Price Inquiry #{order_num} - {item_display}",
            status=TicketStatus.OPEN.value,
            priority=TicketPriority.HIGH.value
        )
        session.add(ticket)
        await session.flush()

        ticket_msg = TicketMessage(
            ticket_id=ticket.id,
            sender_type=TicketSenderType.USER.value,
            message=f"Hello, I would like to inquire about price and ordering details for '{item_display}' (Inquiry #{order_num}). Please let me know the final price and delivery options."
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
            f"✅ <b>Your Price Inquiry has been submitted!</b>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"🔖 <b>Tracking ID:</b> <code>#{order_num}</code>\n"
            f"🛍 <b>Product:</b> <b>{item_display}</b>\n"
            f"🎫 <b>Support Ticket:</b> #{ticket.id}\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"Our team is reviewing your request and will provide final pricing, availability, and shipping options shortly via ticket and bot notification."
        )

        from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
        confirm_kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📦 My Orders", callback_data="my_orders")],
            [InlineKeyboardButton(text="📂 Back to Catalog", callback_data="view_categories")]
        ])

        await query.message.answer(confirm_text, reply_markup=confirm_kb)
        await query.answer("Price inquiry submitted successfully! ✅", show_alert=True)
