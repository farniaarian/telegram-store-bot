from aiogram.fsm.context import FSMContext
import logging
from aiogram import Router, F
from aiogram.filters import CommandStart, Command, CommandObject
from aiogram.types import Message, CallbackQuery
from sqlalchemy.future import select

from app.config import settings
from app.database import get_session_context
from app.models.user import User, CustomerType
from app.services.reporting import send_new_user_alert
from app.bot.keyboards.reply import get_main_reply_keyboard
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo

logger = logging.getLogger("store_bot.start")
router = Router(name="start_router")


async def register_or_update_user(
    msg: Message, ref_code: str = None
) -> tuple[User, bool]:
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
                        select(User).where(
                            (User.telegram_id == int(ref_id_str))
                            | (User.id == int(ref_id_str))
                        )
                    )
                    referrer = ref_q.scalar_one_or_none()
                    if referrer and referrer.telegram_id != tg_user.id:
                        referrer_id = referrer.id

            user = User(
                telegram_id=tg_user.id,
                username=tg_user.username,
                full_name=tg_user.full_name or "کاربر عزیز",
                referrer_id=referrer_id,
                customer_type=CustomerType.RETAIL.value,
                preferred_currency="IRT",
                is_blocked=False,
                wallet_balance_irr=0,
            )
            session.add(user)
            await session.commit()
            logger.info(
                f"Registered new customer #{tg_user.id} (@{tg_user.username}), referrer: {referrer_id}"
            )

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
@router.message(F.text.casefold().in_(["cancel", "انصراف", "لغو", "خروج", "بازگشت", "/cancel"]))
async def cmd_cancel(message: Message, state: FSMContext = None):
    if state:
        await state.set_state(None)
    from app.bot.handlers.admin import check_is_admin
    is_admin = await check_is_admin(message.from_user.id)
    await message.answer(
        "✅ عملیات قبلی با موفقیت لغو شد و به منوی اصلی بازگشتید.",
        reply_markup=get_main_reply_keyboard(is_admin=is_admin),
        parse_mode="HTML"
    )

@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject = None, state: FSMContext = None):
    if state:
        await state.set_state(None)
    """Handle /start command with referral attribution and distinct Admin vs Customer experiences"""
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

                p_res = await session.execute(
                    select(Product).where(Product.id == prod_id)
                )
                prod = p_res.scalar_one_or_none()
                if prod:
                    web_url = f"{settings.clean_webapp_url}?prod={prod.id}"
                    is_https = settings.WEBAPP_URL.strip().startswith("https://")
                    user_tg_id = message.from_user.id if message.from_user else ""
                    tg_suffix = f"&telegram_id={user_tg_id}" if user_tg_id else ""
                    btn = (
                        InlineKeyboardButton(
                            text="🛍️ مشاهده و ثبت سفارش در مینی‌اپ",
                            web_app=WebAppInfo(url=web_url),
                        )
                        if is_https
                        else InlineKeyboardButton(
                            text="🛍️ مشاهده و ثبت سفارش در مینی‌اپ",
                            url=f"{web_url}{tg_suffix}",
                        )
                    )
                    prod_kb = InlineKeyboardMarkup(inline_keyboard=[[btn]])

                    caption = (
                        f"🛍️ <b>{prod.title}</b>\n"
                        f"━━━━━━━━━━━━━━━━━━━\n"
                        f"{prod.description[:250] if prod.description else ''}\n\n"
                        f"👇 برای مشاهده جزییات، انتخاب تنوع و خرید دکمه زیر را لمس کنید:"
                    )
                    await message.answer(
                        caption, reply_markup=prod_kb, parse_mode="HTML"
                    )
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

    first_name = message.from_user.first_name if message.from_user else "کاربر گرامی"

    if custom_welcome and custom_welcome.strip():
        welcome_text = custom_welcome.replace("{first_name}", first_name).replace(
            "{store_name}", store_name
        )
    else:
        welcome_text = (
            f"سلام <b>{first_name}</b> عزیز! 👋\n"
            f"به فروشگاه آنلاین <b>{store_name}</b> خوش آمدید! ✨\n\n"
            f"🛍️ {store_slogan}\n"
            f"🔹 تضمین ۱۰۰٪ اصالت کالا و ارسال سریع به سراسر کشور\n"
            f"🔹 قیمت‌ها با واحد <b>{currency_symbol}</b> محاسبه می‌شوند.\n"
            f"🔹 پشتیبانی از پرداخت آنلاین شتابی و کارت به کارت\n\n"
            f"👇 برای شروع خرید، از منوی کیبورد زیر انتخاب فرمایید:"
        )

    reply_kb = get_main_reply_keyboard(is_admin=False)
    await message.answer(welcome_text, reply_markup=reply_kb, parse_mode="HTML")


@router.message(F.text == "📱 فروشگاه آنلاین (Mini App)")
async def tma_clicked_handler(message: Message):
    """Fallback handler when WEBAPP_URL is HTTP/localhost or clicked as regular text button"""
    url = settings.clean_webapp_url
    is_https = settings.WEBAPP_URL.strip().startswith("https://")

    from app.services.storefront_settings import get_storefront_settings

    store_name = settings.STORE_NAME
    try:
        async with get_session_context() as sf_session:
            sf_cfg = await get_storefront_settings(sf_session)
            store_name = sf_cfg.get("store_name") or store_name
    except Exception:
        pass

    if is_https:
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=f"📱 ورود به مینی‌اپ {store_name}",
                        web_app=WebAppInfo(url=url),
                    )
                ]
            ]
        )
        await message.answer(
            f"برای ورود به مینی‌اپ {store_name} دکمه زیر را لمس کنید:", reply_markup=kb
        )
    else:
        user_tg_id = message.from_user.id if message.from_user else ""
        browser_url = f"{url}?telegram_id={user_tg_id}" if user_tg_id else url
        text = (
            f"📱 <b>فروشگاه آنلاین {store_name} (Telegram Mini App)</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "⚠️ <b>توجه مهم امنیتی تلگرام:</b>\n"
            "مینی‌اپ‌های تلگرام طبق ضوابط امنیتی رسمی تلگرام، صرفاً در صورت اتصال به آدرس دارای <b>گواهینامه امنیتی SSL معتبر (پروتکل https://)</b> در پنجره داخلی تلگرام باز می‌شوند.\n\n"
            f"🔗 <b>آدرس تنظیم‌شده فعلی:</b>\n"
            f"<code>{url}</code>\n\n"
            "🌐 <b>مشاهده مستقیم در مرورگر:</b>\n"
            f'👉 <a href="{browser_url}">کلیک کنید: ورود به فروشگاه در مرورگر وب</a>\n\n'
            "💡 <b>چگونه مینی‌اپ را داخل خود تلگرام باز کنیم؟</b>\n"
            "کافیست دامنه اختصاصی خود را طبق راهنمای <code>MULTI_INSTANCE_GUIDE.md</code> یا <code>UBUNTU_DEPLOYMENT_GUIDE.md</code> متصل نموده و در فایل <code>.env</code> قرار دهید:\n"
            "<code>WEBAPP_URL=https://shop.yourdomain.com</code>"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🌐 باز کردن در مرورگر وب", url=browser_url)]
            ]
        )
        await message.answer(
            text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True
        )


@router.message(F.text == "📞 پشتیبانی و درباره ما")
async def support_info(message: Message):
    """About & Contact text"""
    from app.services.storefront_settings import get_storefront_settings

    store_name = settings.STORE_NAME
    store_phone = settings.STORE_PHONE
    store_hours = settings.STORE_HOURS
    store_address = settings.STORE_ADDRESS
    support_id = settings.TELEGRAM_SUPPORT or "@SupportAdmin"
    desc = settings.STORE_DESCRIPTION
    try:
        async with get_session_context() as sf_session:
            sf_cfg = await get_storefront_settings(sf_session)
            store_name = sf_cfg.get("store_name") or store_name
            store_phone = sf_cfg.get("store_phone") or store_phone
            store_hours = sf_cfg.get("store_hours") or store_hours
            store_address = sf_cfg.get("store_address") or store_address
            support_id = sf_cfg.get("telegram_support") or support_id
            desc = sf_cfg.get("store_description") or desc
    except Exception:
        pass

    text = (
        f"ℹ️ <b>درباره فروشگاه آنلاین {store_name}</b> 🤝\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"{desc}\n\n"
        f"📌 <b>ساعات کاری پشتیبانی:</b> {store_hours}\n"
        f"🚚 <b>ارسال سفارشات:</b> تحویل فوری در تهران و ارسال به سراسر کشور\n"
        f"📍 <b>نشانی:</b> {store_address}\n"
        f"📞 <b>تلفن تماس:</b> {store_phone}\n"
        f"💬 <b>ارتباط با پشتیبانی:</b> {support_id}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"با خیال آسوده خرید کنید ✨"
    )
    await message.answer(text, parse_mode="HTML")


from app.bot.keyboards.inline import get_currency_keyboard
from app.services.currency import get_pricing_config, get_eur_rate


@router.message(Command("currency"))
@router.message(F.text == "💱 تغییر واحد پول (ارز)")
async def select_currency_menu(message: Message):
    """Prompt user to choose their preferred display & payment currency"""
    async with get_session_context() as session:
        u_res = await session.execute(
            select(User).where(User.telegram_id == message.from_user.id)
        )
        user = u_res.scalar_one_or_none()
        current_curr = user.preferred_currency if user else "IRT"
        usd_rate, _, _ = await get_pricing_config(session)
        eur_rate = await get_eur_rate(session)

    names = {
        "IRT": "🇮🇷 تومان ایران",
        "USD": "🇺🇸 دلار آمریکا ($)",
        "EUR": "🇪🇺 یورو اروپا (€)",
    }
    curr_name = names.get(current_curr, current_curr)

    text = (
        "💱 <b>تنظیم واحد پول و ارز پیش‌فرض</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"🔹 واحد پول فعلی شما: <b>{curr_name}</b>\n\n"
        f"💵 نرخ جاری دلار: <b>{usd_rate:,.0f} تومان</b>\n"
        f"💶 نرخ جاری یورو: <b>{eur_rate:,.0f} تومان</b>\n\n"
        "لطفاً واحد پول دلخواه خود را برای نمایش قیمت کالاها و شیوه تسویه حساب انتخاب فرمایید:"
    )
    kb = get_currency_keyboard(current_curr)
    await message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("set_curr:"))
async def process_set_currency(query: CallbackQuery):
    """Handle currency choice callback"""
    new_curr = query.data.split(":")[1]
    async with get_session_context() as session:
        u_res = await session.execute(
            select(User).where(User.telegram_id == query.from_user.id)
        )
        user = u_res.scalar_one_or_none()
        if not user:
            user = User(
                telegram_id=query.from_user.id,
                username=query.from_user.username,
                full_name=query.from_user.full_name,
                preferred_currency=new_curr,
            )
            session.add(user)
        else:
            user.preferred_currency = new_curr
        await session.commit()

    names = {
        "IRT": "🇮🇷 تومان ایران",
        "USD": "🇺🇸 دلار آمریکا ($)",
        "EUR": "🇪🇺 یورو اروپا (€)",
    }
    curr_name = names.get(new_curr, new_curr)

    await query.answer(f"واحد پول به {curr_name} تغییر یافت! ✨", show_alert=True)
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

