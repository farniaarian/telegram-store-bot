import logging
from datetime import datetime, timezone
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from sqlalchemy.future import select
from sqlalchemy import desc, func
from sqlalchemy.orm import selectinload
import jdatetime

from app.config import settings
from app.database import get_session_context
from app.models.order import Order, OrderStatus
from app.models.product import Product
from app.models.card import BankCard
from app.models.setting import AppSetting
from app.bot.keyboards.inline import get_admin_main_keyboard
from app.bot.keyboards.reply import get_admin_reply_keyboard, get_main_reply_keyboard
from app.services.currency import (
    fetch_live_usd_rate,
    update_all_product_prices,
    get_pricing_config,
    get_eur_rate,
)
from app.services.reporting import (
    send_daily_sales_report,
    ensure_supergroup_topics,
    get_supergroup_config,
)
from app.services.backup import send_backup_to_chat

logger = logging.getLogger("store_bot.admin")
router = Router(name="admin_router")


async def check_is_admin(telegram_id: int) -> bool:
    """Check if a Telegram ID has admin privileges (via .env or DB settings)"""
    if telegram_id in settings.admin_ids:
        return True
    try:
        async with get_session_context() as session:
            res = await session.execute(
                select(AppSetting).where(AppSetting.key == "admin_ids")
            )
            setting = res.scalar_one_or_none()
            if setting and setting.value:
                for x in setting.value.split(","):
                    x = x.strip()
                    if x.isdigit() and int(x) == telegram_id:
                        return True
    except Exception as e:
        logger.warning(f"Error checking admin status in DB: {e}")
    return False


def is_admin(telegram_id: int) -> bool:
    return telegram_id in settings.admin_ids


@router.message(Command("myid"))
@router.message(Command("id"))
@router.message(Command("check_group"))
@router.message(Command("check_supergroup"))
@router.message(F.text == "🆔 شناسه اکانت من (/myid)")
async def cmd_my_id(message: Message):
    """Returns the user's Telegram ID, group diagnostics if in a group, and admin status"""
    user_id = message.from_user.id
    username = (
        f"@{message.from_user.username}" if message.from_user.username else "ندارد"
    )
    is_adm = await check_is_admin(user_id)
    status_badge = (
        "👑 <b>مدیر فروشگاه (Admin)</b>"
        if is_adm
        else "👤 <b>مشتری عادی (Customer)</b>"
    )

    text = (
        f"🆔 <b>شناسه تلگرام شما:</b> <code>{user_id}</code>\n"
        f"👤 <b>نام شما:</b> {message.from_user.full_name}\n"
        f"🏷 <b>نام کاربری:</b> {username}\n"
        f"🚦 <b>وضعیت دسترسی:</b> {status_badge}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
    )

    if message.chat.type in ["group", "supergroup"]:
        chat = message.chat
        text += (
            f"👥 <b>شناسه این گروه (Chat ID):</b> <code>{chat.id}</code>\n"
            f"🏷 <b>عنوان گروه:</b> {chat.title}\n"
            f"📁 <b>نوع ساختار گروه:</b> <code>{chat.type}</code>\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
        )
        from app.services.reporting import check_supergroup_readiness

        is_ready, readiness_msg = await check_supergroup_readiness(message.bot, chat.id)
        text += f"📊 <b>وضعیت دسترسی و سازگاری تاپیک‌ها:</b>\n{readiness_msg}\n"
        if is_ready:
            text += "\n💡 جهت ایجاد خودکار تاپیک‌ها، دستور /setup_topics را در همین گروه ارسال کنید.\n"
        text += "━━━━━━━━━━━━━━━━━━━\n"

    if not is_adm:
        text += f"ℹ️ برای دسترسی به پنل مدیریت، کافیست شناسه <code>{user_id}</code> را در متغیر <code>ADMIN_IDS</code> تنظیم کنید."
    else:
        text += (
            "✅ شما به عنوان ادمین ربات دسترسی کامل به پنل مدیریت دارید.\n"
            "برای مشاهده پنل دستور /admin را ارسال کنید."
        )

    await message.answer(text, parse_mode="HTML")


@router.message(Command("admin"))
@router.message(F.text == "👑 پنل مدیریت (ادمین)")
@router.message(F.text == "👑 پنل مدیریت فروشگاه")
@router.message(F.text == "👑 ورود به پنل مدیریت فروشگاه")
async def show_admin_panel(message: Message):
    """Show in-bot admin menu"""
    if not (await check_is_admin(message.from_user.id)):
        await message.answer("⛔️ شما دسترسی به بخش مدیریت ندارید.")
        return

    async with get_session_context() as session:
        # Quick stats
        today_start = (
            datetime.now(timezone.utc)
            .replace(tzinfo=None)
            .replace(hour=0, minute=0, second=0, microsecond=0)
        )
        today_res = await session.execute(
            select(func.count(Order.id)).where(Order.created_at >= today_start)
        )
        today_orders_count = today_res.scalar() or 0

        pending_res = await session.execute(
            select(func.count(Order.id)).where(
                Order.status == OrderStatus.PENDING_APPROVAL.value
            )
        )
        pending_count = pending_res.scalar() or 0

        rate, margin, fee = await get_pricing_config(session)
        eur_rate = await get_eur_rate(session)

    text = (
        "👑 <b>پنل اختصاصی مدیریت فروشگاه (تلگرام)</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"🛒 <b>سفارش‌های امروز:</b> <b>{today_orders_count} عدد</b> | ⏳ <b>فیش‌های منتظر:</b> <b>{pending_count} عدد</b>\n"
        f"💵 <b>نرخ دلار:</b> {rate:,.0f} ت | <b>نرخ یورو:</b> {eur_rate:,.0f} ت\n"
        f"📈 <b>درصد سود فروشگاه:</b> {margin}٪ | <b>کارمزد ثابت:</b> {fee:,.0f} ت\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "از گزینه‌های زیر اقدام نمایید:"
    )
    reply_kb = get_admin_reply_keyboard()
    await message.answer("منوی دکمه‌های ادمین برای شما فعال شد 🛠", reply_markup=reply_kb)
    await message.answer(text, reply_markup=get_admin_main_keyboard())


@router.callback_query(F.data == "admin_stats")
async def cb_admin_stats(query: CallbackQuery):
    if not (await check_is_admin(query.from_user.id)):
        await query.answer("عدم دسترسی!", show_alert=True)
        return

    async with get_session_context() as session:
        today_start = (
            datetime.now(timezone.utc)
            .replace(tzinfo=None)
            .replace(hour=0, minute=0, second=0, microsecond=0)
        )

        # Today orders
        today_res = await session.execute(
            select(Order).where(Order.created_at >= today_start)
        )
        today_orders = today_res.scalars().all()
        today_revenue = sum(
            o.total_amount_irr
            for o in today_orders
            if o.status in [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]
        )

        # All time
        total_orders_res = await session.execute(select(func.count(Order.id)))
        total_orders_count = total_orders_res.scalar() or 0

        total_rev_res = await session.execute(
            select(func.sum(Order.total_amount_irr)).where(
                Order.status.in_(
                    [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]
                )
            )
        )
        total_revenue = total_rev_res.scalar() or 0

    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")
    msg = (
        f"📊 <b>آمار و عملکرد فروشگاه</b>\n"
        f"🗓 {j_now}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🔹 <b>سفارش‌های امروز:</b> {len(today_orders)}\n"
        f"💰 <b>درآمد امروز:</b> <b>{today_revenue:,.0f} تومان</b>\n\n"
        f"🔹 <b>کل سفارش‌های ثبت‌شده:</b> {total_orders_count}\n"
        f"💎 <b>مجموع کل فروش تاریخ:</b> <b>{total_revenue:,.0f} تومان</b>\n"
        f"━━━━━━━━━━━━━━━━━━━"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔙 بازگشت به منوی ادمین", callback_data="admin_home"
                )
            ]
        ]
    )
    await query.message.edit_text(msg, reply_markup=kb)
    await query.answer()


@router.callback_query(F.data == "admin_pending_receipts")
async def cb_admin_pending_receipts(query: CallbackQuery):
    if not (await check_is_admin(query.from_user.id)):
        await query.answer("عدم دسترسی!", show_alert=True)
        return

    async with get_session_context() as session:
        res = await session.execute(
            select(Order)
            .options(selectinload(Order.user), selectinload(Order.bank_card))
            .where(Order.status == OrderStatus.PENDING_APPROVAL.value)
            .order_by(desc(Order.created_at))
            .limit(5)
        )
        orders = res.scalars().all()

    if not orders:
        await query.answer("هیچ فیشی در انتظار تایید وجود ندارد! 🎉", show_alert=True)
        return

    await query.answer()
    for o in orders:
        j_date = jdatetime.datetime.fromgregorian(datetime=o.created_at).strftime(
            "%Y/%m/%d %H:%M"
        )
        card_text = (
            f"{o.bank_card.bank_name} ({o.bank_card.cardholder_name})"
            if o.bank_card
            else "نامشخص"
        )
        text = (
            f"🧾 <b>سفارش:</b> <code>{o.order_number}</code>\n"
            f"👤 مشتری: {o.shipping_full_name} (@{o.user.username if o.user else ''})\n"
            f"💰 مبلغ: <b>{o.total_amount_irr:,.0f} تومان</b>\n"
            f"💳 کارت واریز: {card_text}\n"
            f"🗓 زمان: {j_date}"
        )
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✅ تایید فیش", callback_data=f"approve_rcpt:{o.id}"
                    ),
                    InlineKeyboardButton(
                        text="❌ رد فیش", callback_data=f"reject_rcpt:{o.id}"
                    ),
                ]
            ]
        )
        await query.message.answer(text, reply_markup=kb)


@router.callback_query(F.data == "admin_stock_alerts")
async def cb_admin_stock_alerts(query: CallbackQuery):
    if not (await check_is_admin(query.from_user.id)):
        await query.answer("عدم دسترسی!", show_alert=True)
        return

    async with get_session_context() as session:
        res = await session.execute(
            select(Product).where(
                Product.stock_quantity <= Product.low_stock_threshold,
                Product.is_active.is_(True),
            )
        )
        prods = res.scalars().all()

    if not prods:
        await query.answer("تمام محصولات دارای موجودی کافی هستند! ✅", show_alert=True)
        return

    lines = ["⚠️ <b>لیست کالاهای رو به اتمام / ناموجود:</b>\n━━━━━━━━━━━━━━━━━━━"]
    for p in prods:
        badge = (
            "🚨 صفر (ناموجود)" if p.stock_quantity == 0 else f"{p.stock_quantity} عدد"
        )
        lines.append(
            f"▫️ <b>{p.title}</b>\n   موجودی: {badge} (حداقل آستانه: {p.low_stock_threshold})\n   قیمت: {p.current_price_irr:,.0f} ت"
        )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔙 بازگشت", callback_data="admin_home")]
        ]
    )
    await query.message.edit_text("\n".join(lines), reply_markup=kb)
    await query.answer()


@router.callback_query(F.data == "admin_update_dollar")
async def cb_admin_update_dollar(query: CallbackQuery):
    if not (await check_is_admin(query.from_user.id)):
        await query.answer("عدم دسترسی!", show_alert=True)
        return

    await query.answer("در حال استعلام نرخ روز و آپدیت قیمت‌ها...")
    live_rate = await fetch_live_usd_rate()

    async with get_session_context() as session:
        count = await update_all_product_prices(session, new_rate=live_rate)
        rate, margin, _ = await get_pricing_config(session)

    rate_text = (
        f"{live_rate:,.0f} تومان" if live_rate else f"{rate:,.0f} تومان (تنظیمات)"
    )
    msg = (
        f"✅ <b>به‌روزرسانی قیمت‌ها با موفقیت انجام شد!</b>\n\n"
        f"💵 نرخ دلار اعمال شده: <b>{rate_text}</b>\n"
        f"📈 درصد سود فرمول: {margin}%\n"
        f"🔄 تعداد محصولات بازنویسی شده: <b>{count} کالا</b>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔙 بازگشت", callback_data="admin_home")]
        ]
    )
    await query.message.edit_text(msg, reply_markup=kb)


@router.callback_query(F.data == "admin_cards_info")
async def cb_admin_cards_info(query: CallbackQuery):
    if not (await check_is_admin(query.from_user.id)):
        await query.answer("عدم دسترسی!", show_alert=True)
        return

    async with get_session_context() as session:
        res = await session.execute(select(BankCard).order_by(BankCard.id))
        cards = res.scalars().all()

    if not cards:
        await query.answer("هیچ کارت بانکی در سیستم تعریف نشده است.", show_alert=True)
        return

    lines = ["💳 <b>وضعیت کارت‌های بانکی Round-Robin:</b>\n━━━━━━━━━━━━━━━━━━━"]
    for c in cards:
        status_icon = "🟢 فعال" if c.is_active else "🔴 غیرفعال"
        tg_info = (
            f" | مسئول: {c.assigned_telegram_user}" if c.assigned_telegram_user else ""
        )
        lines.append(
            f"🏦 <b>{c.bank_name} - {c.cardholder_name}</b>\n"
            f"   شماره: <code>{c.card_number}</code>\n"
            f"   وضعیت: {status_icon}{tg_info} | ارجاع: {c.usage_count} بار\n"
        )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔙 بازگشت", callback_data="admin_home")]
        ]
    )
    await query.message.edit_text("\n".join(lines), reply_markup=kb)
    await query.answer()


@router.callback_query(F.data == "admin_send_report")
async def cb_admin_send_report(query: CallbackQuery):
    if not (await check_is_admin(query.from_user.id)):
        await query.answer("عدم دسترسی!", show_alert=True)
        return

    async with get_session_context() as session:
        await send_daily_sales_report(query.bot, session)

    await query.answer(
        "گزارش فروش با موفقیت به تاپیک سوپرگروه ارسال شد! 🚀", show_alert=True
    )


@router.callback_query(F.data == "admin_get_backup")
@router.message(F.text == "💾 دانلود فوری بکاپ دیتابیس")
@router.message(Command("backup"))
async def handle_get_backup(event: Message | CallbackQuery):
    """Generates an on-demand database or full system backup menu"""
    user_id = event.from_user.id
    if not (await check_is_admin(user_id)):
        if isinstance(event, CallbackQuery):
            await event.answer("عدم دسترسی!", show_alert=True)
        else:
            await event.answer("⛔️ شما دسترسی به این بخش را ندارید.")
        return

    text = (
        "💾 <b>انتخاب نوع نسخه پشتیبان (Backup)</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "لطفاً نوع فایل پشتیبان مورد نظر خود را انتخاب کنید:\n\n"
        "۱. <b>💾 نسخه پایگاه داده (.sqlite.gz):</b>\n"
        "• فوق‌العاده سریع و کم‌حجم\n"
        "• شامل کلیه اطلاعات متنی، محصولات، قیمت‌ها، سفارشات، مشتریان و تنظیمات برند\n\n"
        "۲. <b>📦 نسخه کامل سیستم (.zip):</b>\n"
        "• فایل آرشیو جامع\n"
        "• شامل پایگاه داده + کلیه تصاویر فیزیکی برند، لوگو، تصاویر کالاها و فیش‌های واریزی"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💾 دریافت بکاپ دیتابیس (Gz)",
                    callback_data="admin_do_backup:db",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="📦 دریافت بکاپ کامل سیستم (Zip)",
                    callback_data="admin_do_backup:full",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🔙 بازگشت به منوی ادمین", callback_data="admin_home"
                )
            ],
        ]
    )

    if isinstance(event, CallbackQuery):
        await event.message.answer(text, reply_markup=kb, parse_mode="HTML")
        await event.answer()
    else:
        await event.answer(text, reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data.startswith("admin_do_backup:"))
async def handle_do_backup(call: CallbackQuery):
    """Executes the backup generation and transmits the document to the admin"""
    user_id = call.from_user.id
    if not (await check_is_admin(user_id)):
        await call.answer("عدم دسترسی!", show_alert=True)
        return

    backup_type = call.data.split(":")[-1]  # "db" or "full"
    bot = call.bot
    chat_id = call.message.chat.id

    msg_wait = (
        "در حال ایجاد و فشرده‌سازی نسخه کامل سیستم (دیتابیس + تصاویر)... ⏳"
        if backup_type == "full"
        else "در حال آماده‌سازی فایل دیتابیس... ⏳"
    )
    await call.answer(msg_wait)
    wait_msg = await bot.send_message(chat_id, f"⏳ {msg_wait}")

    success = await send_backup_to_chat(bot, chat_id, backup_type=backup_type)
    try:
        await bot.delete_message(chat_id, wait_msg.message_id)
    except Exception:
        pass

    if not success:
        await bot.send_message(
            chat_id,
            "❌ در ایجاد یا ارسال فایل پشتیبان مشکلی پیش آمد. برای فایل‌های بسیار حجیم، لطفاً مستقیماً از بخش تنظیمات وب‌پنل مدیریت دانلود نمایید.",
        )


@router.callback_query(F.data == "admin_view_as_customer")
@router.message(F.text == "🛍 مشاهده نمای مشتری")
async def handle_view_as_customer(event: Message | CallbackQuery):
    """Switches the admin view to normal customer storefront view"""
    user_id = event.from_user.id
    if not (await check_is_admin(user_id)):
        return

    customer_kb = get_main_reply_keyboard(is_admin=True)
    msg = (
        "🛍 <b>نمای فروشگاه از نگاه مشتری</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "اکنون شما کاتالوگ و منوها را دقیقاً همانند یک مشتری مشاهده می‌کنید.\n"
        "برای تست می‌توانید کالاها را ببینید، جستجو کنید یا به سبد خرید اضافه نمایید.\n\n"
        "👑 برای بازگشت به پنل مدیریت، روی دکمه «<b>👑 ورود به پنل مدیریت فروشگاه</b>» در پایین صفحه بزنید."
    )
    if isinstance(event, CallbackQuery):
        await event.message.answer(msg, reply_markup=customer_kb, parse_mode="HTML")
        await event.answer()
    else:
        await event.answer(msg, reply_markup=customer_kb, parse_mode="HTML")


@router.callback_query(F.data == "admin_setup_topics")
@router.message(Command("setup_topics"))
async def handle_setup_topics(event: Message | CallbackQuery):
    """Automatically provisions all 5 forum topics in the supergroup"""
    user_id = event.from_user.id
    if not (await check_is_admin(user_id)):
        if isinstance(event, CallbackQuery):
            await event.answer("عدم دسترسی!", show_alert=True)
        else:
            await event.answer("⛔️ شما دسترسی به این بخش را ندارید.")
        return

    bot = event.bot
    async with get_session_context() as session:
        # If run inside a supergroup, remember this supergroup_id!
        if isinstance(event, Message) and event.chat.type in ["supergroup", "group"]:
            from app.models.setting import AppSetting

            res = await session.execute(
                select(AppSetting).where(AppSetting.key == "supergroup_id")
            )
            setting = res.scalar_one_or_none()
            if setting:
                setting.value = str(event.chat.id)
            else:
                session.add(
                    AppSetting(
                        key="supergroup_id",
                        value=str(event.chat.id),
                        description="Supergroup ID",
                    )
                )
            await session.commit()
            logger.info(f"Updated SUPERGROUP_ID from chat command to {event.chat.id}")

        sg_conf = await get_supergroup_config(session)
        supergroup_id = sg_conf.get("supergroup_id")

        if not supergroup_id or supergroup_id == 0:
            msg = (
                "⚠️ <b>شناسه سوپرگروه تنظیم نشده است!</b>\n"
                "برای ساخت تاپیک‌ها یا این دستور را داخل همان سوپرگروه ارسال کنید یا شناسه سوپرگروه را در متغیر <code>SUPERGROUP_ID</code> فایل <code>.env</code> یا در وب‌پنل وارد کنید."
            )
            if isinstance(event, CallbackQuery):
                await event.message.answer(msg, parse_mode="HTML")
                await event.answer()
            else:
                await event.answer(msg, parse_mode="HTML")
            return

        # Provision topics
        conf = await ensure_supergroup_topics(bot, session)

    errors = conf.get("_errors", [])
    has_valid_topics = any(
        conf.get(k) and conf.get(k) != 0
        for k in [
            "topic_orders_id",
            "topic_receipts_id",
            "topic_active_orders_id",
            "topic_inventory_id",
            "topic_backups_id",
            "topic_users_id",
        ]
    )

    if errors or not has_valid_topics:
        err_items = (
            "\n".join([f"  ▫️ {e}" for e in errors])
            if errors
            else "  ▫️ تلگرام هیچ تاپیکی ایجاد نکرد (عدم بازگشت شناسه)"
        )
        res_text = (
            "⚠️ <b>خطا در ساخت تاپیک‌های سوپرگروه:</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"{err_items}\n\n"
            "🔍 <b>راهنمای حل مشکل در تلگرام:</b>\n"
            "۱. در تنظیمات سوپرگروه (Edit Group)، گزینه <b>Topics (موضوعات)</b> باید حتماً <b>فعال (ON)</b> باشد.\n"
            "۲. ربات باید در گروه <b>Admin</b> باشد و دسترسی <b>Manage Topics (مدیریت موضوعات)</b> به آن داده شده باشد.\n"
            "۳. این دستور را مستقیماً داخل همان سوپرگروه ارسال کنید تا شناسه چت به طور دقیق تنظیم شود.\n\n"
            "💡 <b>روش دستی (سریع و آسان):</b>\n"
            "می‌توانید تاپیک‌ها را دستی در گروه بسازید، روی هر کدام راست‌کلیک کرده و 'Copy Link' را بزنید. عدد انتهای لینک (مثلاً <code>42</code>) را در وب‌پنل بخش <b>«تنظیمات فروشگاه ⬅️ سوپرگروه»</b> وارد و ذخیره کنید."
        )
    else:
        res_text = (
            "✅ <b>تاپیک‌های سوپرگروه با موفقیت تنظیم شدند:</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"🛒 <b>سفارشات و گزارش‌ها:</b> تاپیک #{conf.get('topic_orders_id', 'نامشخص')}\n"
            f"💳 <b>فیش‌های واریزی و حسابداری:</b> تاپیک #{conf.get('topic_receipts_id', 'نامشخص')}\n"
            f"🚚 <b>سفارش‌های فعال و ارسال:</b> تاپیک #{conf.get('topic_active_orders_id', 'نامشخص')}\n"
            f"⚠️ <b>هشدار انبار:</b> تاپیک #{conf.get('topic_inventory_id', 'نامشخص')}\n"
            f"💾 <b>بکاپ‌های دیتابیس:</b> تاپیک #{conf.get('topic_backups_id', 'نامشخص')}\n"
            f"👤 <b>مدیریت کاربران:</b> تاپیک #{conf.get('topic_users_id', 'نامشخص')}\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "✨ اکنون ربات تمام رویدادها را به صورت دسته‌بندی شده به تاپیک مربوطه ارسال می‌کند."
        )
    if isinstance(event, CallbackQuery):
        await event.message.answer(res_text, parse_mode="HTML")
        await event.answer()
    else:
        await event.answer(res_text, parse_mode="HTML")


# Admin Reply Keyboard Actions
@router.message(F.text == "📊 آمار لحظه‌ای فروش")
async def handle_admin_stats_msg(message: Message):
    if not (await check_is_admin(message.from_user.id)):
        return
    async with get_session_context() as session:
        today_start = (
            datetime.now(timezone.utc)
            .replace(tzinfo=None)
            .replace(hour=0, minute=0, second=0, microsecond=0)
        )
        today_res = await session.execute(
            select(Order).where(Order.created_at >= today_start)
        )
        today_orders = today_res.scalars().all()
        today_revenue = sum(
            o.total_amount_irr
            for o in today_orders
            if o.status in [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]
        )
        total_orders_res = await session.execute(select(func.count(Order.id)))
        total_orders_count = total_orders_res.scalar() or 0
        total_rev_res = await session.execute(
            select(func.sum(Order.total_amount_irr)).where(
                Order.status.in_(
                    [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]
                )
            )
        )
        total_revenue = total_rev_res.scalar() or 0

    j_now = jdatetime.datetime.now().strftime("%Y/%m/%d - %H:%M")
    msg = (
        f"📊 <b>آمار و عملکرد فروشگاه</b>\n"
        f"🗓 {j_now}\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🔹 <b>سفارش‌های امروز:</b> {len(today_orders)}\n"
        f"💰 <b>درآمد امروز:</b> <b>{today_revenue:,.0f} تومان</b>\n\n"
        f"🔹 <b>کل سفارش‌های تاریخ:</b> {total_orders_count}\n"
        f"💎 <b>مجموع کل فروش:</b> <b>{total_revenue:,.0f} تومان</b>\n"
        f"━━━━━━━━━━━━━━━━━━━"
    )
    await message.answer(msg, parse_mode="HTML")


@router.message(F.text == "⏳ فیش‌های در انتظار بررسی")
async def handle_pending_receipts_msg(message: Message):
    if not (await check_is_admin(message.from_user.id)):
        return
    async with get_session_context() as session:
        res = await session.execute(
            select(Order)
            .where(Order.status == OrderStatus.PENDING_APPROVAL.value)
            .order_by(Order.created_at.desc())
            .limit(10)
        )
        orders = res.scalars().all()

    if not orders:
        await message.answer(
            "✅ هیچ فیش واریزی در انتظار بررسی وجود ندارد. همه بررسی شده‌اند!"
        )
        return

    text = f"🧾 <b>تعداد {len(orders)} فیش در انتظار بررسی:</b>\n━━━━━━━━━━━━━━━━━━━\n"
    for o in orders:
        text += f"▫️ شماره سفارش: <code>{o.order_number}</code> | مبلغ: {o.total_amount_irr:,.0f} ت\n"
    text += "\n💡 جهت تایید یا رد سریع فیش‌ها، به تاپیک «فیش‌های واریزی» در سوپرگروه یا وب‌پنل مراجعه فرمایید."
    await message.answer(text, parse_mode="HTML")


@router.message(F.text == "💵 استعلام نرخ ارز و سود")
async def handle_pricing_info_msg(message: Message):
    if not (await check_is_admin(message.from_user.id)):
        return
    if settings.STORE_CURRENCY != "IRT":
        await message.answer(
            f"ℹ️ <b>سیستم قیمت‌گذاری ارزی غیرفعال است</b>\n\n"
            f"این فروشگاه با واحد پول محلی <b>{settings.STORE_CURRENCY}</b> فعالیت می‌کند و تمام قیمت‌های منو به‌صورت مستقیم، ثابت و بدون وابستگی به نوسانات دلار/تومان مدیریت می‌شوند.",
            parse_mode="HTML",
        )
        return

    async with get_session_context() as session:
        rate, margin, fee = await get_pricing_config(session)
        eur_rate = await get_eur_rate(session)

    text = (
        "💵 <b>تنظیمات نرخ ارز و درصد سود فروشگاه</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"🇺🇸 <b>نرخ جاری دلار:</b> {rate:,.0f} تومان\n"
        f"🇪🇺 <b>نرخ جاری یورو:</b> {eur_rate:,.0f} تومان\n"
        f"📈 <b>درصد سود کلی (مارجین):</b> {margin}٪\n"
        f"📦 <b>هزینه ثابت بسته‌بندی:</b> {fee:,.0f} تومان\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "💡 برای به‌روزرسانی نرخ آنلاین از صرافی‌ها، دستور /admin را ارسال نمایید."
    )
    await message.answer(text, parse_mode="HTML")


@router.message(F.text == "⚠️ هشدار کسری موجودی انبار")
async def handle_stock_alerts_msg(message: Message):
    if not (await check_is_admin(message.from_user.id)):
        return
    async with get_session_context() as session:
        low_stock_res = await session.execute(
            select(Product)
            .where(Product.stock_quantity <= 3)
            .order_by(Product.stock_quantity.asc())
        )
        low_products = low_stock_res.scalars().all()

    if not low_products:
        await message.answer(
            "✅ وضعیت انبار عالی است! هیچ کالایی با کسری یا اتمام موجودی وجود ندارد."
        )
        return

    text = f"⚠️ <b>تعداد {len(low_products)} کالا با کسری یا اتمام موجودی:</b>\n━━━━━━━━━━━━━━━━━━━\n"
    for p in low_products:
        status_tag = (
            "❌ اتمام موجودی (۰ عدد)"
            if p.stock_quantity <= 0
            else f"⚠️ موجودی کم ({p.stock_quantity} عدد)"
        )
        text += f"▫️ <b>{p.title}</b>: {status_tag}\n"
    await message.answer(text, parse_mode="HTML")


@router.callback_query(F.data == "admin_home")
async def cb_admin_home(query: CallbackQuery):
    if not (await check_is_admin(query.from_user.id)):
        await query.answer("عدم دسترسی!", show_alert=True)
        return
    await show_admin_panel(query.message)
    await query.answer()
