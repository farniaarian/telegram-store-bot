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
                full_name=tg_user.full_name or "کاربر عزیز",
                referrer_id=referrer_id,
                customer_type=CustomerType.RETAIL.value,
                preferred_currency="IRT",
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

@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject = None):
    """Handle /start command with referral attribution and distinct Admin vs Customer experiences"""
    ref_code = command.args if command else None
    user, is_new = await register_or_update_user(message, ref_code)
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
                    btn = InlineKeyboardButton(text="🛍️ مشاهده و ثبت سفارش در مینی‌اپ", web_app=WebAppInfo(url=web_url)) if is_https else InlineKeyboardButton(text="🛍️ مشاهده و ثبت سفارش در مینی‌اپ", url=f"{web_url}{tg_suffix}")
                    prod_kb = InlineKeyboardMarkup(inline_keyboard=[[btn]])

                    caption = (
                        f"🐾 <b>{prod.title}</b>\n"
                        f"━━━━━━━━━━━━━━━━━━━\n"
                        f"{prod.description[:250] if prod.description else ''}\n\n"
                        f"👇 برای مشاهده جزییات، انتخاب تنوع و خرید دکمه زیر را لمس کنید:"
                    )
                    await message.answer(caption, reply_markup=prod_kb, parse_mode="HTML")
                    return
        except Exception as e:
            logger.warning(f"Error handling product deep link: {e}")

    welcome_text = (
        f"سلام <b>{message.from_user.first_name}</b> عزیز! 👋\n"
        f"به پت‌شاپ آنلاین <b>maneli.pet</b> خوش آمدید! 🐾\n\n"
        f"🐱 عرضه بهترین غذاهای خشک و کنسروی سگ و گربه با ضمانت اصالت\n"
        f"🦴 انواع تشویقی، مکمل‌های تقویتی، خاک بستر و ملزومات حیوانات خانگی\n"
        f"🔹 قیمت‌ها بر اساس <b>نرخ روز ارز</b> به صورت لحظه‌ای محاسبه می‌شوند.\n"
        f"🔹 پشتیبانی از پرداخت ریالی (کارت به کارت شتاب) و ارزی (PayPal، Visa، MasterCard).\n\n"
        f"👇 برای شروع خرید، از منوی کیبورد زیر انتخاب فرمایید:"
    )

    reply_kb = get_main_reply_keyboard(is_admin=False)
    await message.answer(welcome_text, reply_markup=reply_kb, parse_mode="HTML")

@router.message(F.text == "📱 فروشگاه آنلاین (Mini App)")
async def tma_clicked_handler(message: Message):
    """Fallback handler when WEBAPP_URL is HTTP/localhost or clicked as regular text button"""
    url = settings.clean_webapp_url
    is_https = settings.WEBAPP_URL.strip().startswith("https://")

    if is_https:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📱 ورود به مینی‌اپ maneli.pet", web_app=WebAppInfo(url=url))]
        ])
        await message.answer("برای ورود به مینی‌اپ فروشگاه دکمه زیر را لمس کنید:", reply_markup=kb)
    else:
        user_tg_id = message.from_user.id if message.from_user else ""
        browser_url = f"{url}?telegram_id={user_tg_id}" if user_tg_id else url
        text = (
            "📱 <b>پت‌شاپ آنلاین تحت وب maneli.pet (Telegram Mini App)</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "⚠️ <b>توجه مهم امنیتی تلگرام:</b>\n"
            "مینی‌اپ‌های تلگرام طبق ضوابط امنیتی رسمی تلگرام، صرفاً در صورت اتصال به آدرس دارای <b>گواهینامه امنیتی SSL معتبر (پروتکل https://)</b> در پنجره داخلی تلگرام باز می‌شوند.\n\n"
            f"🔗 <b>آدرس تنظیم‌شده فعلی:</b>\n"
            f"<code>{url}</code>\n\n"
            "🌐 <b>مشاهده مستقیم در مرورگر:</b>\n"
            f"👉 <a href=\"{browser_url}\">کلیک کنید: ورود به پت‌شاپ در مرورگر وب</a>\n\n"
            "💡 <b>چگونه مینی‌اپ را داخل خود تلگرام باز کنیم؟</b>\n"
            "کافیست دامنه اختصاصی خود را طبق بخش ۶ راهنمای <code>UBUNTU_DEPLOYMENT_GUIDE.md</code> متصل نموده و در فایل <code>.env</code> قرار دهید:\n"
            "<code>WEBAPP_URL=https://shop.yourdomain.com</code>"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🌐 باز کردن در مرورگر وب", url=browser_url)]
        ])
        await message.answer(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)

@router.message(F.text == "📞 پشتیبانی و درباره ما")
async def support_info(message: Message):
    """About & Contact text"""
    text = (
        "ℹ️ <b>درباره پت‌شاپ آنلاین maneli.pet</b> 🐾\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "پت‌شاپ مانلی با تعهد به سلامت و کیفیت زندگی حیوانات خانگی، برترین برندهای بین‌المللی و داخلی غذای سگ، گربه، تشویقی و بهداشتی را با بهترین قیمت و ضمانت اصالت عرضه می‌نماید.\n\n"
        "📌 <b>ساعات کاری پشتیبانی:</b> همه روزه ۹ الی ۲۱\n"
        "🚚 <b>ارسال سفارشات:</b> ارسال فوری با پیک در تهران و پست پیشتاز به سراسر کشور\n"
        "💬 <b>ارتباط با پشتیبانی:</b> @SupportAdmin\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "با خیال آسوده خرید کنید ✨"
    )
    await message.answer(text)

from app.bot.keyboards.inline import get_categories_keyboard, get_currency_keyboard
from app.services.currency import get_pricing_config, get_eur_rate

@router.message(Command("currency"))
@router.message(F.text == "💱 تغییر واحد پول (ارز)")
async def select_currency_menu(message: Message):
    """Prompt user to choose their preferred display & payment currency"""
    async with get_session_context() as session:
        u_res = await session.execute(select(User).where(User.telegram_id == message.from_user.id))
        user = u_res.scalar_one_or_none()
        current_curr = user.preferred_currency if user else "IRT"
        usd_rate, _, _ = await get_pricing_config(session)
        eur_rate = await get_eur_rate(session)

    names = {"IRT": "🇮🇷 تومان ایران", "USD": "🇺🇸 دلار آمریکا ($)", "EUR": "🇪🇺 یورو اروپا (€)"}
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

    names = {"IRT": "🇮🇷 تومان ایران", "USD": "🇺🇸 دلار آمریکا ($)", "EUR": "🇪🇺 یورو اروپا (€)"}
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
