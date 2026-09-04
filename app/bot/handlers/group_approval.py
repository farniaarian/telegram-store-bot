import logging
from datetime import datetime
from aiogram import Router, F
from aiogram.types import CallbackQuery
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.config import settings
from app.database import get_session_context
from app.models.order import Order, OrderStatus
from app.models.user import User
from app.services.inventory import deduct_order_inventory
from app.services.reporting import (
    update_receipt_status_in_group,
    send_low_stock_alert,
    send_active_order_card,
    update_active_order_shipped
)

logger = logging.getLogger("store_bot.approval")
router = Router(name="group_approval_router")

def is_authorized_admin(user_id: int) -> bool:
    return user_id in settings.admin_ids

@router.callback_query(F.data.startswith("approve_rcpt:"))
async def cb_approve_receipt(query: CallbackQuery):
    """Admin approves payment receipt"""
    # Check admin privilege (if private or in group)
    if settings.admin_ids and query.from_user.id not in settings.admin_ids:
        # Check if chat is the supergroup and user is chat administrator
        try:
            member = await query.bot.get_chat_member(query.message.chat.id, query.from_user.id)
            if member.status not in ["creator", "administrator"]:
                await query.answer("⛔️ شما مجاز به تایید این فیش نیستید.", show_alert=True)
                return
        except Exception:
            await query.answer("⛔️ شما مجاز به تایید این فیش نیستید.", show_alert=True)
            return

    order_id = int(query.data.split(":")[1])
    admin_name = query.from_user.full_name or f"@{query.from_user.username}"

    async with get_session_context() as session:
        result = await session.execute(
            select(Order)
            .options(selectinload(Order.user), selectinload(Order.bank_card))
            .where(Order.id == order_id)
        )
        order = result.scalar_one_or_none()

        if not order:
            await query.answer("سفارش مورد نظر یافت نشد!", show_alert=True)
            return

        if order.status == OrderStatus.APPROVED.value:
            await query.answer("این سفارش قبلاً تایید شده است.", show_alert=True)
            return

        order.status = OrderStatus.APPROVED.value
        order.approved_by = admin_name
        order.approved_at = datetime.utcnow()
        await session.commit()

        # Referral reward calculation (Item 11)
        if order.user and order.user.referrer_id:
            try:
                from sqlalchemy import func
                from app.models.wallet import WalletTransaction, WalletTransactionType
                from app.services.currency import get_setting_value

                count_res = await session.execute(
                    select(func.count(Order.id)).where(
                        Order.user_id == order.user.id,
                        Order.status.in_([OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value, OrderStatus.DELIVERED.value])
                    )
                )
                approved_count = count_res.scalar() or 0

                n_pct = float(await get_setting_value(session, "referral_reward_percent", str(settings.DEFAULT_REFERRAL_REWARD_PERCENT)))
                m_lim = int(await get_setting_value(session, "referral_order_limit", str(settings.DEFAULT_REFERRAL_ORDER_LIMIT)))

                if approved_count <= m_lim:
                    reward_irr = int(order.items_total_irr * (n_pct / 100.0))
                    if reward_irr > 0:
                        referrer = await session.get(User, order.user.referrer_id)
                        if referrer:
                            referrer.wallet_balance_irr = (referrer.wallet_balance_irr or 0) + reward_irr
                            w_tx = WalletTransaction(
                                user_id=referrer.id,
                                amount_irr=reward_irr,
                                balance_after_irr=referrer.wallet_balance_irr,
                                tx_type=WalletTransactionType.AFFILIATE_REWARD.value,
                                order_id=order.id,
                                description=f"پاداش معرفی ({n_pct}٪ از سفارش {order.order_number})"
                            )
                            session.add(w_tx)
                            await session.commit()

                            if referrer.telegram_id:
                                try:
                                    ref_text = (
                                        f"🎁 <b>پاداش زیرمجموعه‌گیری به کیف پول شما واریز شد!</b>\n"
                                        f"━━━━━━━━━━━━━━━━━━━\n"
                                        f"یکی از دوستان دعوت‌شده توسط شما خریدی به مبلغ {order.items_total_irr:,.0f} تومان انجام داد.\n"
                                        f"💰 مبلغ <b>{reward_irr:,.0f} تومان</b> ({n_pct}٪) به کیف پول شما افزوده شد.\n"
                                        f"💳 موجودی جدید کیف پول: <b>{referrer.wallet_balance_irr:,.0f} تومان</b>"
                                    )
                                    await query.bot.send_message(chat_id=referrer.telegram_id, text=ref_text, parse_mode="HTML")
                                except Exception as e:
                                    logger.warning(f"Failed to notify referrer: {e}")
            except Exception as e:
                logger.error(f"Error calculating referral reward: {e}")

        # Bi-directional sync with WooCommerce
        try:
            from app.services.woocommerce import update_wc_order_status
            await update_wc_order_status(session, order.id, "APPROVED")
        except Exception:
            pass

        # Deduct inventory & check low stock
        low_stock_prods = await deduct_order_inventory(session, order.id)

        # Update topic message in Supergroup
        await update_receipt_status_in_group(
            bot=query.bot,
            session=session,
            order=order,
            new_status=OrderStatus.APPROVED,
            admin_name=admin_name
        )

        # Send to Active Orders topic for packing & shipping
        await send_active_order_card(query.bot, session, order.id)

        # Trigger inventory alerts if needed
        for prod in low_stock_prods:
            await send_low_stock_alert(query.bot, session, prod)

        # Notify customer in private chat
        if order.user and order.user.telegram_id:
            try:
                customer_msg = (
                    f"🎉 <b>سفارش شما تایید شد!</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"🔖 <b>شماره سفارش:</b> <code>{order.order_number}</code>\n"
                    f"💰 <b>مبلغ:</b> {order.total_amount_irr:,.0f} تومان\n\n"
                    f"فیش واریزی شما توسط بخش مالی تایید شد. کالاها در حال آماده‌سازی و ارسال به آدرس شما می‌باشند.\n"
                    f"از خرید شما متشکریم! ✨"
                )
                await query.bot.send_message(chat_id=order.user.telegram_id, text=customer_msg)
            except Exception as e:
                logger.warning(f"Failed to notify customer about order approval: {e}")

    await query.answer("✅ فیش واریزی با موفقیت تایید و موجودی انبار کسر شد.")
    
    # If the callback came from a message with inline keyboard in private chat, edit it
    if query.message.chat.type == "private":
        await query.message.edit_reply_markup(reply_markup=None)
        await query.message.answer(f"✅ سفارش {order.order_number} تایید شد.")

@router.callback_query(F.data.startswith("reject_rcpt:"))
async def cb_reject_receipt(query: CallbackQuery):
    """Admin rejects payment receipt"""
    if settings.admin_ids and query.from_user.id not in settings.admin_ids:
        try:
            member = await query.bot.get_chat_member(query.message.chat.id, query.from_user.id)
            if member.status not in ["creator", "administrator"]:
                await query.answer("⛔️ شما مجاز به رد این فیش نیستید.", show_alert=True)
                return
        except Exception:
            await query.answer("⛔️ شما مجاز به رد این فیش نیستید.", show_alert=True)
            return

    order_id = int(query.data.split(":")[1])
    admin_name = query.from_user.full_name or f"@{query.from_user.username}"

    async with get_session_context() as session:
        result = await session.execute(
            select(Order)
            .options(selectinload(Order.user), selectinload(Order.bank_card))
            .where(Order.id == order_id)
        )
        order = result.scalar_one_or_none()

        if not order:
            await query.answer("سفارش یافت نشد!", show_alert=True)
            return

        order.status = OrderStatus.REJECTED.value
        order.approved_by = admin_name
        order.reject_reason = "فیش نامعتبر یا عدم احراز واریز"
        await session.commit()

        # Bi-directional sync with WooCommerce
        try:
            from app.services.woocommerce import update_wc_order_status
            await update_wc_order_status(session, order.id, "REJECTED")
        except Exception:
            pass

        # Update topic message in Supergroup
        await update_receipt_status_in_group(
            bot=query.bot,
            session=session,
            order=order,
            new_status=OrderStatus.REJECTED,
            admin_name=admin_name,
            reason=order.reject_reason
        )

        # Notify customer
        if order.user and order.user.telegram_id:
            try:
                customer_msg = (
                    f"❌ <b>عدم تایید فیش پرداختی</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"سفارش شماره <code>{order.order_number}</code>\n\n"
                    f"فیش واریزی ارسال‌شده برای این سفارش مورد تایید بخش مالی قرار نگرفت.\n"
                    f"در صورتی که واریز را انجام داده‌اید، لطفاً جهت بررسی با پشتیبانی تماس بگیرید."
                )
                await query.bot.send_message(chat_id=order.user.telegram_id, text=customer_msg)
            except Exception as e:
                logger.warning(f"Failed to notify customer about order rejection: {e}")

    await query.answer("❌ فیش واریزی رد شد و به مشتری اطلاع داده شد.")

    if query.message.chat.type == "private":
        await query.message.edit_reply_markup(reply_markup=None)
        await query.message.answer(f"❌ سفارش {order.order_number} رد شد.")

@router.callback_query(F.data.startswith("mark_shipped:"))
async def cb_mark_shipped_by_member(query: CallbackQuery):
    """
    Any group member can click the button after shipping the order.
    Marks the order as SHIPPED, records member's name, edits topic card,
    and notifies customer in private chat.
    """
    order_id = int(query.data.split(":")[1])
    member_name = query.from_user.full_name or f"@{query.from_user.username}"

    async with get_session_context() as session:
        result = await session.execute(
            select(Order)
            .options(selectinload(Order.user), selectinload(Order.items))
            .where(Order.id == order_id)
        )
        order = result.scalar_one_or_none()

        if not order:
            await query.answer("سفارش یافت نشد!", show_alert=True)
            return

        if order.status == OrderStatus.SHIPPED.value:
            await query.answer("این سفارش قبلاً به عنوان ارسال شده ثبت گردیده است.", show_alert=True)
            return

        # Update order status
        order.status = OrderStatus.SHIPPED.value
        order.shipped_by = member_name
        order.shipped_at = datetime.utcnow()
        await session.commit()

        # Bi-directional sync with WooCommerce
        try:
            from app.services.woocommerce import update_wc_order_status
            await update_wc_order_status(session, order.id, "SHIPPED")
        except Exception:
            pass

        # Update Active Orders topic card
        await update_active_order_shipped(
            bot=query.bot,
            session=session,
            order=order,
            shipped_by_name=member_name
        )

        # Notify Customer
        if order.user and order.user.telegram_id:
            try:
                customer_msg = (
                    f"🚚 <b>سفارش شما تحویل پست/پیک گردید!</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"🔖 <b>شماره سفارش:</b> <code>{order.order_number}</code>\n"
                    f"📦 اقلام سفارش شما بسته‌بندی شده و به مقصد ارسال گردید.\n"
                    f"با تشکر از خرید شما! ✨"
                )
                await query.bot.send_message(chat_id=order.user.telegram_id, text=customer_msg)
            except Exception as e:
                logger.warning(f"Failed to notify customer about shipment: {e}")

    await query.answer("✅ ثبت شد! سفارش به عنوان ارسال شده علامت‌گذاری گردید.")

@router.callback_query(F.data.startswith("adm_user_role:"))
async def cb_adm_user_role(query: CallbackQuery):
    """Toggle customer type between RETAIL and WHOLESALE from supergroup topic"""
    user_id = int(query.data.split(":")[1])
    async with get_session_context() as session:
        user = await session.get(User, user_id)
        if not user:
            await query.answer("کاربر یافت نشد!", show_alert=True)
            return

        new_role = "WHOLESALE" if user.customer_type == "RETAIL" else "RETAIL"
        user.customer_type = new_role
        await session.commit()

        role_name = "عمده‌فروش / همکار" if new_role == "WHOLESALE" else "مشتری عادی"
        await query.answer(f"سطح کاربر به «{role_name}» تغییر یافت.", show_alert=True)

        if user.telegram_id:
            try:
                notify_txt = (
                    f"🔔 <b>بروزرسانی سطح حساب کاربری</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"کاربر گرامی، سطح حساب شما توسط مدیریت فروشگاه به <b>«{role_name}»</b> تغییر یافت.\n"
                )
                if new_role == "WHOLESALE":
                    notify_txt += "از این پس قیمت‌های عمده‌فروشی برای شما در ربات و مینی‌اپ اعمال خواهد شد. ✨"
                await query.bot.send_message(chat_id=user.telegram_id, text=notify_txt, parse_mode="HTML")
            except Exception:
                pass

@router.callback_query(F.data.startswith("adm_user_wallet:"))
async def cb_adm_user_wallet(query: CallbackQuery):
    """Charge user wallet from supergroup topic"""
    user_id = int(query.data.split(":")[1])
    async with get_session_context() as session:
        user = await session.get(User, user_id)
        if not user:
            await query.answer("کاربر یافت نشد!", show_alert=True)
            return

        charge_amount = 200000
        user.wallet_balance_irr = (user.wallet_balance_irr or 0) + charge_amount
        from app.models.wallet import WalletTransaction, WalletTransactionType
        tx = WalletTransaction(
            user_id=user.id,
            amount_irr=charge_amount,
            balance_after_irr=user.wallet_balance_irr,
            tx_type=WalletTransactionType.DEPOSIT.value,
            description=f"شارژ هدیه توسط مدیریت در تاپیک اعضا ({query.from_user.full_name})"
        )
        session.add(tx)
        await session.commit()

        await query.answer(f"مبلغ {charge_amount:,.0f} تومان به کیف پول افزوده شد.\nموجودی جدید: {user.wallet_balance_irr:,.0f} تومان", show_alert=True)

        if user.telegram_id:
            try:
                await query.bot.send_message(
                    chat_id=user.telegram_id,
                    text=f"🎁 <b>شارژ هدیه از سوی مدیریت فروشگاه!</b>\n\nمبلغ <b>{charge_amount:,.0f} تومان</b> به کیف پول شما اضافه شد.\n💳 موجودی فعلی: <b>{user.wallet_balance_irr:,.0f} تومان</b>",
                    parse_mode="HTML"
                )
            except Exception:
                pass

@router.callback_query(F.data.startswith("adm_user_toggle:"))
async def cb_adm_user_toggle(query: CallbackQuery):
    """Block / Unblock user from supergroup topic"""
    user_id = int(query.data.split(":")[1])
    async with get_session_context() as session:
        user = await session.get(User, user_id)
        if not user:
            await query.answer("کاربر یافت نشد!", show_alert=True)
            return

        user.is_blocked = not user.is_blocked
        await session.commit()
        status_txt = "مسدود شد 🚫" if user.is_blocked else "فعال شد 🟢"
        await query.answer(f"وضعیت کاربر: {status_txt}", show_alert=True)

@router.callback_query(F.data.startswith("adm_user_info:"))
async def cb_adm_user_info(query: CallbackQuery):
    """Show details of user from supergroup topic"""
    user_id = int(query.data.split(":")[1])
    async with get_session_context() as session:
        user = await session.get(User, user_id)
        if not user:
            await query.answer("کاربر یافت نشد!", show_alert=True)
            return

        from sqlalchemy import func
        orders_res = await session.execute(
            select(func.count(Order.id), func.coalesce(func.sum(Order.total_amount_irr), 0))
            .where(Order.user_id == user.id, Order.status == OrderStatus.APPROVED.value)
        )
        order_count, total_spent = orders_res.one()

        info = (
            f"👤 کاربر #{user.id}\n"
            f"نام: {user.full_name}\n"
            f"شماره: {user.phone_number or 'ثبت نشده'}\n"
            f"کیف پول: {user.wallet_balance_irr:,.0f} تومان\n"
            f"سفارشات موفق: {order_count} عدد\n"
            f"مجموع خرید: {int(total_spent):,.0f} تومان\n"
            f"نوع حساب: {'عمده‌فروش' if user.customer_type == 'WHOLESALE' else 'عادی'}"
        )
        await query.answer(info, show_alert=True)

