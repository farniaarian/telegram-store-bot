import logging
from aiogram import Router, F
from aiogram.filters import CommandStart, Command, CommandObject
from aiogram.types import Message, CallbackQuery
from sqlalchemy.future import select

from app.config import settings
from app.database import get_session_context
from app.models.user import User, CustomerType
from app.services.reporting import send_new_user_alert
from app.bot.keyboards.reply import get_main_reply_keyboard, get_admin_reply_keyboard
from app.bot.keyboards.inline import get_categories_keyboard
from app.models.product import Category
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo

from aiogram.fsm.context import FSMContext

logger = logging.getLogger("store_bot.start")
router = Router(name="start_router")

async def register_or_update_user(msg: Message, ref_code: str = None) -> tuple[User, bool]:
    """Ensure user is registered in the database, handle referral attribution, and send topic alert"""
    tg_user = msg.from_user
    if not tg_user:
        return None, False

    is_new = False
    referrer = None
    async with get_session_context() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == tg_user.id)
        )
        user = result.scalar_one_or_none()
        if not user:
            is_new = True
            referrer_id = None
            if ref_code and ref_code.startswith("ref_"):
                ref_id_str = ref_code[4:]
                if ref_id_str.isdigit():
                    ref_q = await session.execute(
                        select(User).where((User.telegram_id == int(ref_id_str)) | (User.id == int(ref_id_str)))
                    )
                    referrer = ref_q.scalar_one_or_none()
                    if referrer and referrer.telegram_id != tg_user.id:
                        referrer_id = referrer.id

            user = User(
                telegram_id=tg_user.id,
                username=tg_user.username,
                full_name=tg_user.full_name or "Dear Customer",
                referrer_id=referrer_id,
                customer_type=CustomerType.RETAIL.value,
                preferred_currency="USD",
                is_blocked=False,
                wallet_balance_irr=0
            )
            session.add(user)
            await session.commit()
            logger.info(f"Registered new customer #{tg_user.id} (@{tg_user.username}), referrer: {referrer_id}")

            # Send immediate alert to dedicated supergroup topic (Item 8)
            try:
                await send_new_user_alert(msg.bot, user, session, referrer=referrer)
            except Exception as e:
                logger.warning(f"Failed to send new user alert: {e}")
        else:
            # Update info if changed
            if user.username != tg_user.username or user.full_name != tg_user.full_name:
                user.username = tg_user.username
                user.full_name = tg_user.full_name
                await session.commit()
        return user, is_new

@router.message(Command("cancel"))
@router.message(F.text.casefold().in_(["cancel", "exit", "back", "/cancel"]))
async def cmd_cancel(message: Message, state: FSMContext = None):
    """Cancel any active conversational state and return customer to main menu"""
    if state:
        await state.set_state(None)
    from app.bot.handlers.admin import check_is_admin
    is_admin = await check_is_admin(message.from_user.id)
    await message.answer(
        "✅ <b>Previous action cancelled.</b> Returned to main menu.",
        reply_markup=get_main_reply_keyboard(is_admin=is_admin),
        parse_mode="HTML"
    )

@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject = None, state: FSMContext = None):
    """Handle /start command with referral attribution and distinct Admin vs Customer experiences"""
    if state:
        await state.set_state(None)
    ref_code = command.args if command else None
    user, is_new = await register_or_update_user(message, ref_code)

    # Handle direct web login deep link (e.g. /start login_xyz)
    if ref_code and ref_code.startswith("login_"):
        token = ref_code.replace("login_", "").strip()
        from app.web.routes.customer_auth import get_bot_login_token

        login_data = await get_bot_login_token(token)
        if not login_data or login_data.get("status") != "pending":
            await message.answer(
                "⚠️ *لینک ورود به وب‌سایت منقضی شده است.*\n\n"
                "لطفاً به صفحه ورود در سایت بازگردید و مجدداً روی دکمه ورود با تلگرام کلیک کنید.",
                parse_mode="Markdown",
            )
            return

        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✅ ورود و تایید هویت",
                        callback_data=f"web_login:confirm:{token}",
                    )
                ],
                [
                    InlineKeyboardButton(
                        text="❌ لغو",
                        callback_data=f"web_login:cancel:{token}",
                    )
                ],
            ]
        )
        user_name = user.full_name if user else message.from_user.full_name or "کاربر"
        await message.answer(
            f"🔐 *درخواست ورود به حساب کاربری*\n\n"
            f"سلام *{user_name}* عزیز! 👋\n\n"
            f"درخواست ورود به حساب کاربری شما در وب‌سایت *{settings.STORE_NAME}* دریافت شد.\n\n"
            f"آیا ورود به سایت را تایید می‌کنید؟",
            reply_markup=kb,
            parse_mode="Markdown",
        )
        return

    from app.bot.handlers.admin import check_is_admin, show_admin_panel
    is_admin = await check_is_admin(message.from_user.id)

    if is_admin:
        # Dedicated Admin Welcome & Panel
        await show_admin_panel(message)
        return

    # Handle direct product deep link (e.g. /start prod_12)
    if ref_code and ref_code.startswith("prod_"):
        try:
            prod_id = int(ref_code.replace("prod_", ""))
            async with get_session_context() as session:
                from app.models.product import Product
                p_res = await session.execute(select(Product).where(Product.id == prod_id))
                prod = p_res.scalar_one_or_none()
                if prod:
                    web_url = f"{settings.clean_webapp_url}?prod={prod.id}"
                    is_https = settings.WEBAPP_URL.strip().startswith("https://")
                    user_tg_id = message.from_user.id if message.from_user else ""
                    tg_suffix = f"&telegram_id={user_tg_id}" if user_tg_id else ""
                    btn = InlineKeyboardButton(text="🛍️ View & Order in Mini App", web_app=WebAppInfo(url=web_url)) if is_https else InlineKeyboardButton(text="🛍️ View & Order in Mini App", url=f"{web_url}{tg_suffix}")
                    prod_kb = InlineKeyboardMarkup(inline_keyboard=[[btn]])

                    caption = (
                        f"🛍️ <b>{prod.title}</b>\n"
                        f"━━━━━━━━━━━━━━━━━━━\n"
                        f"Price: <b>{prod.formatted_price_usd}</b> ({prod.formatted_price_eur})\n\n"
                        f"{prod.description[:250] if prod.description else ''}\n\n"
                        f"👇 Tap below to view details and order in Mini App:"
                    )
                    await message.answer(caption, reply_markup=prod_kb, parse_mode="HTML")
                    return
        except Exception as e:
            logger.warning(f"Error handling product deep link: {e}")

    # Fetch dynamic storefront branding
    from app.services.storefront_settings import get_storefront_settings
    store_name = settings.STORE_NAME
    custom_welcome = ""
    store_slogan = settings.STORE_SLOGAN
    currency_symbol = settings.STORE_CURRENCY_SYMBOL
    currency_code = settings.STORE_CURRENCY
    try:
        async with get_session_context() as sf_session:
            sf_cfg = await get_storefront_settings(sf_session)
            store_name = sf_cfg.get("store_name") or store_name
            store_slogan = sf_cfg.get("store_slogan") or store_slogan
            custom_welcome = sf_cfg.get("bot_welcome_message") or ""
            currency_symbol = sf_cfg.get("currency_symbol") or currency_symbol
            currency_code = sf_cfg.get("currency") or currency_code
    except Exception as e:
        logger.warning(f"Could not load dynamic storefront branding for bot: {e}")

    first_name = message.from_user.first_name if message.from_user else "Customer"

    if custom_welcome and custom_welcome.strip():
        welcome_text = custom_welcome.replace("{first_name}", first_name).replace("{store_name}", store_name)
    else:
        welcome_text = (
            f"Hello <b>{first_name}</b>! 👋\n"
            f"Welcome to <b>{store_name}</b>! ✨\n\n"
            f"📱 <b>Browse catalog, explore limited-time drops, countdowns, and manage your wishlist</b> seamlessly inside our official <b>Telegram Mini App</b>.\n\n"
            f"🤖 This bot serves as your direct communications hub:\n"
            f"• 💬 Live customer support & online tickets\n"
            f"• 🔐 Instant 1-click magic login to our web store\n"
            f"• 📦 Real-time parcel & order tracking\n"
            f"• 💰 Referral earnings & wallet balance\n\n"
            f"👇 Tap below to launch the Mini App and start shopping:"
        )

    reply_kb = get_main_reply_keyboard(is_admin=False)
    await message.answer(welcome_text, reply_markup=reply_kb, parse_mode="HTML")

@router.message(F.text.in_(["📱 Online Store (Mini App)", "📱 فروشگاه آنلاین (Mini App)", "📱 ورود به فروشگاه آنلاین (Mini App)"]))
async def tma_clicked_handler(message: Message):
    """Fallback handler when WEBAPP_URL is HTTP/localhost or clicked as regular text button"""
    url = settings.clean_webapp_url
    is_https = settings.WEBAPP_URL.strip().startswith("https://")

    if is_https:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📱 Launch Store Mini App", web_app=WebAppInfo(url=url))]
        ])
        await message.answer("Tap below to open the Store Mini App:", reply_markup=kb)
    else:
        user_tg_id = message.from_user.id if message.from_user else ""
        browser_url = f"{url}?telegram_id={user_tg_id}" if user_tg_id else url
        text = (
            "📱 <b>Online Store (Telegram Mini App)</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"🔗 <b>Store URL:</b>\n"
            f"<code>{url}</code>\n\n"
            "🌐 <b>Open in Browser:</b>\n"
            f"👉 <a href=\"{browser_url}\">Click here to open Storefront in Browser</a>\n"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🌐 Open in Browser", url=browser_url)]
        ])
        await message.answer(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)

@router.message(Command("auth"))
@router.message(Command("login"))
@router.message(F.text.in_(["🔐 Login & Magic Link", "🔐 احراز هویت و ورود به سایت"]))
async def customer_auth_handler(message: Message):
    """Provide one-click magic login into the web storefront and account status"""
    from app.web.routes.customer_auth import generate_customer_magic_login_token

    tg_id = message.from_user.id
    user_name = message.from_user.full_name or "Valued Customer"

    magic_token = generate_customer_magic_login_token(tg_id)
    base_url = settings.WEBAPP_URL.rstrip("/").replace("/webapp", "")
    if not base_url.startswith("http"):
        base_url = f"https://{base_url}" if base_url else "https://shop.maneli.pet"
    
    login_url = f"{base_url}/auth/magic-login?token={magic_token}"
    is_https = settings.WEBAPP_URL.strip().startswith("https://")
    web_app_url = settings.clean_webapp_url

    kb_rows = [
        [
            InlineKeyboardButton(
                text="🌐 Instant Web Login (Magic Link)",
                url=login_url,
            )
        ]
    ]
    if is_https:
        kb_rows.append([
            InlineKeyboardButton(
                text="📱 Open Store Mini App",
                web_app=WebAppInfo(url=web_app_url),
            )
        ])

    kb = InlineKeyboardMarkup(inline_keyboard=kb_rows)

    text = (
        f"🔐 <b>Instant Web Store Authentication</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"Hello <b>{user_name}</b>! 👋\n\n"
        f"🔹 <b>Your Telegram ID:</b> <code>{tg_id}</code>\n"
        f"🔹 <b>Account Status:</b> Verified ✅\n\n"
        f"Tap the button below to log in directly to your web storefront account without needing a password (valid for 10 minutes):"
    )
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.message(Command("tickets"))
@router.message(Command("support"))
@router.message(F.text.in_(["💬 Online Support & Tickets", "💬 پشتیبانی و تیکت آنلاین"]))
async def customer_tickets_handler(message: Message):
    """View tickets, open new ticket, and contact support"""
    from app.models.ticket import Ticket, TicketStatus
    from app.models.user import User

    tg_id = message.from_user.id
    async with get_session_context() as session:
        u_res = await session.execute(select(User).where(User.telegram_id == tg_id))
        user = u_res.scalar_one_or_none()
        
        user_tickets = []
        if user:
            t_res = await session.execute(
                select(Ticket)
                .where(Ticket.user_id == user.id)
                .order_by(Ticket.id.desc())
                .limit(5)
            )
            user_tickets = t_res.scalars().all()

    web_url = f"{settings.clean_webapp_url}#tickets"
    is_https = settings.WEBAPP_URL.strip().startswith("https://")
    support_id = settings.TELEGRAM_SUPPORT or "@SupportAdmin"

    kb_rows = []
    if is_https:
        kb_rows.append([
            InlineKeyboardButton(
                text="🎫 Create & View Tickets in Mini App",
                web_app=WebAppInfo(url=web_url),
            )
        ])
    
    if support_id.startswith("@"):
        kb_rows.append([
            InlineKeyboardButton(
                text="💬 Chat with Support Admin",
                url=f"https://t.me/{support_id.lstrip('@')}",
            )
        ])

    kb = InlineKeyboardMarkup(inline_keyboard=kb_rows) if kb_rows else None

    tickets_summary = ""
    if user_tickets:
        tickets_summary = "📋 <b>Your Recent Tickets:</b>\n"
        for t in user_tickets:
            st = "🟢 Open" if t.status == TicketStatus.OPEN.value else ("🟡 In Progress" if t.status == TicketStatus.IN_PROGRESS.value else "⚪ Closed")
            tickets_summary += f"• Ticket #{t.id} - <b>{t.subject}</b> ({st})\n"
        tickets_summary += "\n"
    else:
        tickets_summary = "You have no active support tickets.\n\n"

    text = (
        f"💬 <b>Customer Support & Help Center - {settings.STORE_NAME}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"{tickets_summary}"
        f"📌 You can submit a ticket 24/7 and our support specialists will assist you promptly.\n\n"
        f"💬 Direct Support Handle: {support_id}"
    )
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.message(F.text.in_(["📞 Support & Contact", "📞 تماس و درباره ما", "📞 پشتیبانی و درباره ما", "تماس با ما", "درباره ما"]))
async def support_info(message: Message):
    """About & Contact text"""
    text = (
        "ℹ️ <b>Customer Support & Contact</b> 🤝\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "We are dedicated to providing premium quality products with guaranteed authenticity and fast delivery across US and Europe.\n\n"
        "📌 <b>Support Hours:</b> Monday - Saturday, 9:00 AM - 8:00 PM UTC\n"
        "🚚 <b>Shipping:</b> Fast tracked international delivery\n"
        "💬 <b>Support Contact:</b> @SupportAdmin\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "Shop with confidence! ✨"
    )
    await message.answer(text, parse_mode="HTML")

from app.bot.keyboards.inline import get_categories_keyboard, get_currency_keyboard
from app.services.currency import get_pricing_config, get_eur_rate

@router.message(Command("currency"))
@router.message(F.text == "💱 Currency (USD / EUR)")
async def select_currency_menu(message: Message):
    """Prompt user to choose their preferred display & payment currency"""
    async with get_session_context() as session:
        u_res = await session.execute(select(User).where(User.telegram_id == message.from_user.id))
        user = u_res.scalar_one_or_none()
        current_curr = user.preferred_currency if user else "USD"

    names = {"USD": "🇺🇸 US Dollar ($)", "EUR": "🇪🇺 Euro (€)"}
    curr_name = names.get(current_curr, current_curr)

    text = (
        "💱 <b>Preferred Currency Settings</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"🔹 Current currency: <b>{curr_name}</b>\n\n"
        "Select your preferred currency for product prices and checkout:"
    )
    kb = get_currency_keyboard(current_curr)
    await message.answer(text, reply_markup=kb, parse_mode="HTML")

@router.callback_query(F.data.startswith("set_curr:"))
async def process_set_currency(query: CallbackQuery):
    """Handle currency choice callback"""
    new_curr = query.data.split(":")[1]
    async with get_session_context() as session:
        u_res = await session.execute(select(User).where(User.telegram_id == query.from_user.id))
        user = u_res.scalar_one_or_none()
        if not user:
            user = User(
                telegram_id=query.from_user.id,
                username=query.from_user.username,
                full_name=query.from_user.full_name,
                preferred_currency=new_curr
            )
            session.add(user)
        else:
            user.preferred_currency = new_curr
        await session.commit()

    names = {"USD": "🇺🇸 US Dollar ($)", "EUR": "🇪🇺 Euro (€)"}
    curr_name = names.get(new_curr, new_curr)

    await query.answer(f"Currency updated to {curr_name}! ✨", show_alert=True)
    kb = get_currency_keyboard(new_curr)
    try:
        await query.message.edit_reply_markup(reply_markup=kb)
    except Exception:
        pass

@router.callback_query(F.data == "noop")
async def callback_noop(query: CallbackQuery):
    await query.answer()


@router.callback_query(F.data.startswith("web_login:confirm:"))
async def handle_confirm_web_login(callback: CallbackQuery):
    token = callback.data.split("web_login:confirm:")[1].strip()
    from app.web.routes.customer_auth import get_bot_login_token, set_bot_login_token
    import time

    login_data = await get_bot_login_token(token)
    if not login_data or login_data.get("status") != "pending":
        await callback.answer("این درخواست منقضی شده است.", show_alert=True)
        try:
            await callback.message.edit_text("⚠️ این درخواست ورود منقضی شده است.")
        except Exception:
            pass
        return

    async with get_session_context() as session:
        res = await session.execute(
            select(User).where(User.telegram_id == callback.from_user.id)
        )
        user = res.scalar_one_or_none()
        if not user:
            user = User(
                telegram_id=callback.from_user.id,
                username=callback.from_user.username,
                full_name=callback.from_user.full_name or f"User_{callback.from_user.id}",
                customer_type=CustomerType.RETAIL.value,
                preferred_currency="IRT",
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)

    await set_bot_login_token(
        token,
        {
            "status": "confirmed",
            "user_id": user.id,
            "telegram_id": user.telegram_id,
            "confirmed_at": time.time(),
        },
    )

    await callback.answer("ورود شما با موفقیت تایید شد! 🎉")
    try:
        await callback.message.edit_text(
            f"✅ *ورود به وب‌سایت با موفقیت تایید شد!*\n\n"
            f"حساب کاربری شما متصل گردید. اکنون مرورگر شما به صورت خودکار وارد حساب کاربری خواهد شد.",
            parse_mode="Markdown",
        )
    except Exception:
        pass


@router.callback_query(F.data.startswith("web_login:cancel:"))
async def handle_cancel_web_login(callback: CallbackQuery):
    token = callback.data.split("web_login:cancel:")[1].strip()
    from app.web.routes.customer_auth import set_bot_login_token
    import time

    await set_bot_login_token(
        token, {"status": "cancelled", "cancelled_at": time.time()}
    )
    await callback.answer("درخواست ورود لغو شد.")
    try:
        await callback.message.edit_text("❌ درخواست ورود به سایت لغو گردید.")
    except Exception:
        pass

