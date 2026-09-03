import logging
from aiogram import Router, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, CallbackQuery
from sqlalchemy.future import select

from app.config import settings
from app.database import get_session_context
from app.models.user import User
from app.bot.keyboards.reply import get_main_reply_keyboard
from app.bot.keyboards.inline import get_categories_keyboard
from app.models.product import Category

logger = logging.getLogger("store_bot.start")
router = Router(name="start_router")

async def register_or_update_user(msg: Message) -> User:
    """Ensure user is registered in the database"""
    tg_user = msg.from_user
    if not tg_user:
        return None

    async with get_session_context() as session:
        result = await session.execute(
            select(User).where(User.telegram_id == tg_user.id)
        )
        user = result.scalar_one_or_none()
        if not user:
            user = User(
                telegram_id=tg_user.id,
                username=tg_user.username,
                full_name=tg_user.full_name or "کاربر عزیز",
            )
            session.add(user)
            await session.commit()
            logger.info(f"Registered new customer #{tg_user.id} (@{tg_user.username})")
        else:
            # Update info if changed
            if user.username != tg_user.username or user.full_name != tg_user.full_name:
                user.username = tg_user.username
                user.full_name = tg_user.full_name
                await session.commit()
        return user

@router.message(CommandStart())
async def cmd_start(message: Message):
    """Handle /start command"""
    await register_or_update_user(message)
    is_admin = message.from_user.id in settings.admin_ids

    welcome_text = (
        f"سلام <b>{message.from_user.first_name}</b> عزیز! 👋\n"
        f"به فروشگاه اینترنتی ما خوش آمدید. 🛍\n\n"
        f"🔹 تمامی قیمت‌ها بر اساس <b>نرخ روز دلار</b> محاسبه و به‌روزرسانی می‌شوند.\n"
        f"🔹 پرداخت به صورت واریز کارت به کارت با فیش واریزی معتبر انجام می‌پذیرد.\n"
        f"🔹 سفارش شما پس از بررسی در سریع‌ترین زمان بسته‌بندی و ارسال خواهد شد.\n\n"
        f"برای شروع خرید، از منوی زیر دسته‌بندی کالاها را انتخاب کنید:"
    )

    reply_kb = get_main_reply_keyboard(is_admin=is_admin)
    await message.answer(welcome_text, reply_markup=reply_kb)

    # Also show categories inline
    async with get_session_context() as session:
        result = await session.execute(select(Category).where(Category.is_active.is_(True)))
        categories = result.scalars().all()
        inline_kb = get_categories_keyboard(categories)
        await message.answer("📂 <b>دسته‌بندی‌های محصولات:</b>", reply_markup=inline_kb)

@router.message(F.text == "📞 پشتیبانی و درباره ما")
async def support_info(message: Message):
    """About & Contact text"""
    text = (
        "ℹ️ <b>درباره فروشگاه ما</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "ما متعهدیم باکیفیت‌ترین محصولات را با قیمت واقعی و منصفانه در اختیار شما قرار دهیم.\n\n"
        "📌 <b>ساعات کاری پشتیبانی:</b> همه روزه ۹ الی ۲۱\n"
        "🚚 <b>ارسال سفارشات:</b> ارسال با پست پیشتاز و تیپاکس به سراسر کشور\n"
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
