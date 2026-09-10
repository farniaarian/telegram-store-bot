import logging
from datetime import datetime, timezone
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from sqlalchemy.future import select
from sqlalchemy import desc, func
from sqlalchemy.orm import selectinload

from app.config import settings
from app.database import get_session_context
from app.models.order import Order, OrderStatus
from app.models.product import Product
from app.models.card import BankCard
from app.models.setting import AppSetting
from app.bot.keyboards.inline import get_admin_main_keyboard
from app.bot.keyboards.reply import get_admin_reply_keyboard, get_main_reply_keyboard
from app.services.currency import fetch_live_fx_rate, update_all_product_prices, get_pricing_config, get_eur_rate, DEFAULT_EUR_USD_RATE
from app.services.reporting import send_daily_sales_report, ensure_supergroup_topics, get_supergroup_config
from app.services.backup import send_backup_to_chat

logger = logging.getLogger("store_bot.admin")
router = Router(name="admin_router")

async def check_is_admin(telegram_id: int) -> bool:
    """Check if a Telegram ID has admin privileges (via .env or DB settings)"""
    if telegram_id in settings.admin_ids:
        return True
    try:
        async with get_session_context() as session:
            res = await session.execute(select(AppSetting).where(AppSetting.key == "admin_ids"))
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
@router.message(F.text.in_(["🆔 My Telegram ID (/myid)", "🆔 شناسه اکانت من (/myid)"]))
async def cmd_my_id(message: Message):
    """Returns the user's Telegram ID, group diagnostics if in a group, and admin status"""
    user_id = message.from_user.id
    username = f"@{message.from_user.username}" if message.from_user.username else "None"
    is_adm = await check_is_admin(user_id)
    status_badge = "👑 <b>Store Administrator (Admin)</b>" if is_adm else "👤 <b>Customer</b>"

    text = (
        f"🆔 <b>Your Telegram ID:</b> <code>{user_id}</code>\n"
        f"👤 <b>Name:</b> {message.from_user.full_name}\n"
        f"🏷 <b>Username:</b> {username}\n"
        f"🚦 <b>Access Status:</b> {status_badge}\n"
        "━━━━━━━━━━━━━━━━━━━\n"
    )

    if message.chat.type in ["group", "supergroup"]:
        chat = message.chat
        text += (
            f"👥 <b>Group Chat ID:</b> <code>{chat.id}</code>\n"
            f"🏷 <b>Title:</b> {chat.title}\n"
            f"📁 <b>Chat Type:</b> <code>{chat.type}</code>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
        )
        from app.services.reporting import check_supergroup_readiness
        is_ready, readiness_msg = await check_supergroup_readiness(message.bot, chat.id)
        text += f"📊 <b>Topic Readiness Status:</b>\n{readiness_msg}\n"
        if is_ready:
            text += "\n💡 Send /setup_topics in this group to automatically provision topics.\n"
        text += "━━━━━━━━━━━━━━━━━━━\n"

    if not is_adm:
        text += (
            f"ℹ️ To gain administrator access, add ID <code>{user_id}</code> to <code>ADMIN_IDS</code> in your server <code>.env</code> file or configure it in the Web Admin settings."
        )
    else:
        text += (
            "✅ You have full administrator privileges.\n"
            "Type /admin or tap «Admin Dashboard» to manage your store."
        )

    await message.answer(text, parse_mode="HTML")

@router.message(Command("admin"))
@router.message(F.text.in_(["👑 Admin Dashboard", "👑 پنل مدیریت (ادمین)", "👑 پنل مدیریت فروشگاه"]))
async def show_admin_panel(message: Message):
    """Show in-bot admin menu"""
    if not (await check_is_admin(message.from_user.id)):
        await message.answer("⛔️ You do not have administrator access.")
        return

    async with get_session_context() as session:
        # Quick stats
        pending_res = await session.execute(
            select(func.count(Order.id)).where(Order.status == OrderStatus.PENDING_APPROVAL.value)
        )
        pending_count = pending_res.scalar() or 0

        rate, margin, fee = await get_pricing_config(session)
        eur_rate = await get_eur_rate(session)

    text = (
        "👑 <b>Store Admin Dashboard (Telegram)</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"⏳ <b>Pending Verification:</b> <b>{pending_count} orders</b>\n"
        f"💵 <b>USD FX Base:</b> $1.00 USD | <b>EUR Rate:</b> €{eur_rate:,.4f}\n"
        f"📈 <b>Store Margin:</b> {margin}% | <b>Fixed Fee:</b> ${fee:,.2f} USD\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "Select an action below:"
    )
    reply_kb = get_admin_reply_keyboard()
    await message.answer("Admin navigation enabled 🛠", reply_markup=reply_kb)
    await message.answer(text, reply_markup=get_admin_main_keyboard(), parse_mode="HTML")

@router.callback_query(F.data == "admin_stats")
async def cb_admin_stats(query: CallbackQuery):
    if not (await check_is_admin(query.from_user.id)):
        await query.answer("Unauthorized!", show_alert=True)
        return

    async with get_session_context() as session:
        today_start = datetime.now(timezone.utc).replace(tzinfo=None).replace(hour=0, minute=0, second=0, microsecond=0)

        # Today orders
        today_res = await session.execute(
            select(Order).where(Order.created_at >= today_start)
        )
        today_orders = today_res.scalars().all()
        today_revenue_cents = sum(o.total_amount_irr for o in today_orders if o.status in [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value])
        today_revenue_usd = float(today_revenue_cents or 0) / 100.0

        # All time
        total_orders_res = await session.execute(select(func.count(Order.id)))
        total_orders_count = total_orders_res.scalar() or 0

        total_rev_res = await session.execute(
            select(func.sum(Order.total_amount_irr)).where(Order.status.in_([OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]))
        )
        total_revenue_cents = total_rev_res.scalar() or 0
        total_revenue_usd = float(total_revenue_cents or 0) / 100.0

    now_str = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%b %d, %Y - %H:%M UTC")
    msg = (
        "📊 <b>Store Analytics & Revenue</b>\n"
        f"🗓 {now_str}\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"🔹 <b>Orders Today:</b> {len(today_orders)}\n"
        f"💰 <b>Revenue Today:</b> <b>${today_revenue_usd:,.2f} USD</b>\n\n"
        f"🔹 <b>Lifetime Orders:</b> {total_orders_count}\n"
        f"💎 <b>Lifetime Revenue:</b> <b>${total_revenue_usd:,.2f} USD</b>\n"
        "━━━━━━━━━━━━━━━━━━━"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Back to Admin Menu", callback_data="admin_home")]
    ])
    await query.message.edit_text(msg, reply_markup=kb, parse_mode="HTML")
    await query.answer()

@router.callback_query(F.data == "admin_pending_receipts")
async def cb_admin_pending_receipts(query: CallbackQuery):
    if not (await check_is_admin(query.from_user.id)):
        await query.answer("Unauthorized!", show_alert=True)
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
        await query.answer("No pending payments awaiting verification! 🎉", show_alert=True)
        return

    await query.answer()
    for o in orders:
        order_date = o.created_at.strftime("%b %d, %Y %H:%M UTC")
        total_usd = float(o.total_amount_irr or 0) / 100.0
        text = (
            f"🧾 <b>Order:</b> <code>{o.order_number}</code>\n"
            f"👤 Customer: {o.shipping_full_name} (@{o.user.username if o.user else ''})\n"
            f"💰 Amount: <b>${total_usd:,.2f} USD</b>\n"
            f"💳 Gateway: {o.payment_gateway_type}\n"
            f"🗓 Date: {order_date}"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Approve", callback_data=f"approve_rcpt:{o.id}"),
                InlineKeyboardButton(text="❌ Reject", callback_data=f"reject_rcpt:{o.id}")
            ]
        ])
        await query.message.answer(text, reply_markup=kb, parse_mode="HTML")

@router.callback_query(F.data == "admin_stock_alerts")
async def cb_admin_stock_alerts(query: CallbackQuery):
    if not (await check_is_admin(query.from_user.id)):
        await query.answer("Unauthorized!", show_alert=True)
        return

    async with get_session_context() as session:
        res = await session.execute(
            select(Product).where(Product.stock_quantity <= Product.low_stock_threshold, Product.is_active.is_(True))
        )
        prods = res.scalars().all()

    if not prods:
        await query.answer("All products have healthy inventory! ✅", show_alert=True)
        return

    lines = ["⚠️ <b>Low Inventory & Out of Stock Alerts:</b>\n━━━━━━━━━━━━━━━━━━━"]
    for p in prods:
        badge = "🚨 0 (Out of stock)" if p.stock_quantity == 0 else f"{p.stock_quantity} units"
        p_usd = float(p.current_price_irr or 0) / 100.0
        lines.append(f"▫️ <b>{p.title}</b>\n   Stock: {badge} (Threshold: {p.low_stock_threshold})\n   Price: ${p_usd:,.2f} USD")

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Back", callback_data="admin_home")]
    ])
    await query.message.edit_text("\n".join(lines), reply_markup=kb, parse_mode="HTML")
    await query.answer()

@router.callback_query(F.data == "admin_update_dollar")
async def cb_admin_update_dollar(query: CallbackQuery):
    if not (await check_is_admin(query.from_user.id)):
        await query.answer("Unauthorized!", show_alert=True)
        return

    await query.answer("Updating FX rates and recalculating prices...")
    live_eur_rate = await fetch_live_fx_rate("USD", "EUR")

    async with get_session_context() as session:
        count = await update_all_product_prices(session, new_rate=1.0)
        _, margin, _ = await get_pricing_config(session)

    msg = (
        "✅ <b>Price Recalculation Complete!</b>\n\n"
        f"💵 USD Baseline: <b>1.00 USD</b>\n"
        f"🇪🇺 EUR Exchange Rate: <b>€{live_eur_rate:,.4f}</b>\n"
        f"📈 Retail Margin: {margin}%\n"
        f"🔄 Catalog Products Updated: <b>{count} items</b>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Back", callback_data="admin_home")]
    ])
    await query.message.edit_text(msg, reply_markup=kb, parse_mode="HTML")

@router.callback_query(F.data == "admin_cards_info")
async def cb_admin_cards_info(query: CallbackQuery):
    if not (await check_is_admin(query.from_user.id)):
        await query.answer("Unauthorized!", show_alert=True)
        return

    async with get_session_context() as session:
        res = await session.execute(select(BankCard).order_by(BankCard.id))
        cards = res.scalars().all()

    if not cards:
        await query.answer("No payment accounts configured yet.", show_alert=True)
        return

    lines = ["💳 <b>Configured Payment Gateways & Accounts:</b>\n━━━━━━━━━━━━━━━━━━━"]
    for c in cards:
        status_icon = "🟢 Active" if c.is_active else "🔴 Inactive"
        lines.append(
            f"🏛 <b>{c.gateway_type} — {c.cardholder_name}</b>\n"
            f"   Account / ID: <code>{c.card_number}</code>\n"
            f"   Status: {status_icon} | Usage: {c.usage_count} orders\n"
        )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Back", callback_data="admin_home")]
    ])
    await query.message.edit_text("\n".join(lines), reply_markup=kb, parse_mode="HTML")
    await query.answer()

@router.callback_query(F.data == "admin_send_report")
async def cb_admin_send_report(query: CallbackQuery):
    if not (await check_is_admin(query.from_user.id)):
        await query.answer("Unauthorized!", show_alert=True)
        return

    async with get_session_context() as session:
        await send_daily_sales_report(query.bot, session)

    await query.answer("Daily sales report sent to supergroup! 🚀", show_alert=True)

@router.callback_query(F.data == "admin_get_backup")
@router.message(F.text.in_(["💾 Download Database Backup", "💾 دانلود فوری بکاپ دیتابیس"]))
@router.message(Command("backup"))
async def handle_get_backup(event: Message | CallbackQuery):
    """Generates an on-demand database or full system backup menu"""
    user_id = event.from_user.id
    if not (await check_is_admin(user_id)):
        if isinstance(event, CallbackQuery):
            await event.answer("عدم دسترسی! / Unauthorized!", show_alert=True)
        else:
            await event.answer("⛔️ شما دسترسی به این بخش را ندارید. / Access denied.")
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

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="💾 دریافت بکاپ دیتابیس (Gz)", callback_data="admin_do_backup:db"),
        ],
        [
            InlineKeyboardButton(text="📦 دریافت بکاپ کامل سیستم (Zip)", callback_data="admin_do_backup:full"),
        ],
        [
            InlineKeyboardButton(text="🔙 بازگشت به منوی ادمین", callback_data="admin_home")
        ]
    ])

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
        await call.answer("عدم دسترسی! / Unauthorized!", show_alert=True)
        return

    backup_type = call.data.split(":")[-1]  # "db" or "full"
    bot = call.bot
    chat_id = call.message.chat.id

    msg_wait = "در حال ایجاد و فشرده‌سازی نسخه کامل سیستم (دیتابیس + تصاویر)... ⏳" if backup_type == "full" else "در حال آماده‌سازی فایل دیتابیس... ⏳"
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
            "❌ در ایجاد یا ارسال فایل پشتیبان مشکلی پیش آمد. برای فایل‌های بسیار حجیم، لطفاً مستقیماً از بخش تنظیمات وب‌پنل مدیریت دانلود نمایید."
        )

@router.callback_query(F.data == "admin_view_as_customer")
@router.message(F.text.in_(["🛍 View Customer Storefront", "🛍 مشاهده نمای مشتری"]))
async def handle_view_as_customer(event: Message | CallbackQuery):
    """Switches the admin view to normal customer storefront view"""
    user_id = event.from_user.id
    if not (await check_is_admin(user_id)):
        return

    customer_kb = get_main_reply_keyboard(is_admin=True)
    msg = (
        "🛍 <b>Customer Storefront View</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "You are now viewing the catalog and customer menus.\n"
        "You can browse products, test searches, and add items to cart.\n\n"
        "👑 To return to the Admin dashboard, tap «<b>👑 Admin Dashboard</b>» in the menu below."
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
            await event.answer("Unauthorized!", show_alert=True)
        else:
            await event.answer("⛔️ You do not have access to this action.")
        return

    bot = event.bot
    async with get_session_context() as session:
        if isinstance(event, Message) and event.chat.type in ["supergroup", "group"]:
            from app.models.setting import AppSetting
            res = await session.execute(select(AppSetting).where(AppSetting.key == "supergroup_id"))
            setting = res.scalar_one_or_none()
            if setting:
                setting.value = str(event.chat.id)
            else:
                session.add(AppSetting(key="supergroup_id", value=str(event.chat.id), description="Supergroup ID"))
            await session.commit()
            logger.info(f"Updated SUPERGROUP_ID from chat command to {event.chat.id}")

        sg_conf = await get_supergroup_config(session)
        supergroup_id = sg_conf.get("supergroup_id")

        if not supergroup_id or supergroup_id == 0:
            msg = (
                "⚠️ <b>Supergroup ID is not configured!</b>\n"
                "Run this command inside your supergroup or configure <code>SUPERGROUP_ID</code> in <code>.env</code>."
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
        conf.get(k) and conf.get(k) != 0 for k in [
            "topic_orders_id", "topic_receipts_id", "topic_active_orders_id",
            "topic_inventory_id", "topic_backups_id", "topic_users_id"
        ]
    )

    if errors or not has_valid_topics:
        err_items = "\n".join([f"  ▫️ {e}" for e in errors]) if errors else "  ▫️ Telegram did not return valid topic IDs"
        res_text = (
            "⚠️ <b>Error setting up Supergroup Topics:</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"{err_items}\n\n"
            "🔍 <b>Troubleshooting:</b>\n"
            "1. In Supergroup Settings (Edit Group), ensure <b>Topics</b> is turned <b>ON</b>.\n"
            "2. Ensure the Bot is an <b>Administrator</b> with <b>Manage Topics</b> permission.\n"
            "3. Run this command directly inside the supergroup to automatically register the Chat ID.\n\n"
            "💡 <b>Manual Setup:</b>\n"
            "Create topics manually in Telegram, right-click 'Copy Link' to get the topic ID number at the end, and save them in the Web Admin Panel under <b>Store Settings</b>."
        )
    else:
        res_text = (
            "✅ <b>Supergroup topics configured successfully:</b>\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            f"🛒 <b>Orders & Reports:</b> Topic #{conf.get('topic_orders_id', 'N/A')}\n"
            f"💳 <b>Receipts & Accounting:</b> Topic #{conf.get('topic_receipts_id', 'N/A')}\n"
            f"🚚 <b>Active Orders & Shipping:</b> Topic #{conf.get('topic_active_orders_id', 'N/A')}\n"
            f"⚠️ <b>Inventory Alerts:</b> Topic #{conf.get('topic_inventory_id', 'N/A')}\n"
            f"💾 <b>Database Backups:</b> Topic #{conf.get('topic_backups_id', 'N/A')}\n"
            f"👤 <b>User Management:</b> Topic #{conf.get('topic_users_id', 'N/A')}\n"
            "━━━━━━━━━━━━━━━━━━━\n"
            "✨ The bot will now route operational alerts to these dedicated topics."
        )
    if isinstance(event, CallbackQuery):
        await event.message.answer(res_text, parse_mode="HTML")
        await event.answer()
    else:
        await event.answer(res_text, parse_mode="HTML")

# Admin Reply Keyboard Actions
@router.message(F.text.in_(["📊 Real-Time Sales Stats", "📊 آمار لحظه‌ای فروش"]))
async def handle_admin_stats_msg(message: Message):
    if not (await check_is_admin(message.from_user.id)):
        return
    async with get_session_context() as session:
        today_start = datetime.now(timezone.utc).replace(tzinfo=None).replace(hour=0, minute=0, second=0, microsecond=0)
        today_res = await session.execute(select(Order).where(Order.created_at >= today_start))
        today_orders = today_res.scalars().all()
        today_revenue_cents = sum(o.total_amount_irr for o in today_orders if o.status in [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value])
        today_revenue_usd = float(today_revenue_cents or 0) / 100.0

        total_orders_res = await session.execute(select(func.count(Order.id)))
        total_orders_count = total_orders_res.scalar() or 0
        total_rev_res = await session.execute(select(func.sum(Order.total_amount_irr)).where(Order.status.in_([OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value])))
        total_revenue_cents = total_rev_res.scalar() or 0
        total_revenue_usd = float(total_revenue_cents or 0) / 100.0

    now_str = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%b %d, %Y - %H:%M UTC")
    msg = (
        "📊 <b>Store Analytics & Revenue</b>\n"
        f"🗓 {now_str}\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        f"🔹 <b>Orders Today:</b> {len(today_orders)}\n"
        f"💰 <b>Revenue Today:</b> <b>${today_revenue_usd:,.2f} USD</b>\n\n"
        f"🔹 <b>Lifetime Orders:</b> {total_orders_count}\n"
        f"💎 <b>Lifetime Revenue:</b> <b>${total_revenue_usd:,.2f} USD</b>\n"
        "━━━━━━━━━━━━━━━━━━━"
    )
    await message.answer(msg, parse_mode="HTML")

@router.message(F.text.in_(["⏳ Pending Orders & Payments", "⏳ فیش‌های در انتظار بررسی"]))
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
        await message.answer("✅ No pending orders awaiting review. All clear!")
        return

    text = f"🧾 <b>{len(orders)} Orders Awaiting Verification:</b>\n━━━━━━━━━━━━━━━━━━━\n"
    for o in orders:
        o_usd = float(o.total_amount_irr or 0) / 100.0
        text += f"▫️ Order: <code>{o.order_number}</code> | Total: ${o_usd:,.2f} USD\n"
    text += "\n💡 You can approve or reject orders in the supergroup Receipts topic or web dashboard."
    await message.answer(text, parse_mode="HTML")

@router.message(F.text.in_(["💵 Exchange Rates & FX", "💵 استعلام نرخ ارز و سود"]))
async def handle_pricing_info_msg(message: Message):
    if not (await check_is_admin(message.from_user.id)):
        return
    async with get_session_context() as session:
        _, margin, fee = await get_pricing_config(session)
        eur_rate = await get_eur_rate(session)

    text = (
        "💵 <b>Exchange Rates & Pricing Configuration</b>\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "🇺🇸 <b>Baseline Currency:</b> USD ($)\n"
        f"🇪🇺 <b>EUR FX Rate:</b> €{eur_rate:,.4f}\n"
        f"📈 <b>Store Margin:</b> {margin}%\n"
        f"📦 <b>Fixed Handling Fee:</b> ${fee:,.2f} USD\n"
        "━━━━━━━━━━━━━━━━━━━\n"
        "💡 To trigger live FX rate refresh, open /admin dashboard."
    )
    await message.answer(text, parse_mode="HTML")

@router.message(F.text.in_(["⚠️ Low Inventory Alerts", "⚠️ هشدار کسری موجودی انبار"]))
async def handle_stock_alerts_msg(message: Message):
    if not (await check_is_admin(message.from_user.id)):
        return
    async with get_session_context() as session:
        low_stock_res = await session.execute(
            select(Product).where(Product.stock_quantity <= 3, Product.is_active.is_(True)).order_by(Product.stock_quantity.asc())
        )
        low_products = low_stock_res.scalars().all()

    if not low_products:
        await message.answer("✅ Inventory status is healthy! No low stock items.")
        return

    text = f"⚠️ <b>{len(low_products)} Products with Low Inventory:</b>\n━━━━━━━━━━━━━━━━━━━\n"
    for p in low_products:
        status_tag = "❌ Out of Stock (0)" if p.stock_quantity <= 0 else f"⚠️ Low Stock ({p.stock_quantity} units)"
        text += f"▫️ <b>{p.title}</b>: {status_tag}\n"
    await message.answer(text, parse_mode="HTML")

@router.callback_query(F.data == "admin_home")
async def cb_admin_home(query: CallbackQuery):
    if not (await check_is_admin(query.from_user.id)):
        await query.answer("Unauthorized!", show_alert=True)
        return
    await show_admin_panel(query.message)
    await query.answer()
