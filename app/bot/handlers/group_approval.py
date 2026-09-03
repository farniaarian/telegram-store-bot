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
