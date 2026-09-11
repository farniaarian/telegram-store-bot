import logging
from datetime import datetime, timezone
from aiogram import Router, F
from aiogram.types import CallbackQuery
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.config import settings
from app.database import get_session_context
from app.models.order import Order, OrderStatus
from app.models.user import User
from app.services.inventory import deduct_order_inventory, restore_order_inventory
from app.services.reporting import (
    update_receipt_status_in_group,
    send_low_stock_alert,
    send_active_order_card,
    update_active_order_shipped
)
from app.services.order_followup import send_order_followup_to_customer
from app.services.gamification import award_loyalty_points, refund_order_wallet_if_needed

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
                await query.answer("⛔️ You are not authorized to approve this payment.", show_alert=True)
                return
        except Exception:
            await query.answer("⛔️ You are not authorized to approve this payment.", show_alert=True)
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
            await query.answer("Order not found.", show_alert=True)
            return

        if order.status == OrderStatus.APPROVED.value:
            await query.answer("This order has already been approved.", show_alert=True)
            return

        order.status = OrderStatus.APPROVED.value
        order.approved_by = admin_name
        order.approved_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await session.commit()
        
        # Award loyalty points
        await award_loyalty_points(session, order.id)

        # Referral reward in points is automatically processed inside award_loyalty_points,
        # allowing referrers/visitors to earn loyalty points and convert them to cash balance anytime.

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
        try:
            await send_order_followup_to_customer(
                bot=query.bot,
                session=session,
                order_id=order.id,
                new_status=OrderStatus.APPROVED.value
            )
        except Exception as e:
            logger.warning(f"Failed to notify customer about order approval: {e}")

    await query.answer("✅ Payment confirmed and order approved.")
    
    # If the callback came from a message with inline keyboard in private chat, edit it
    if query.message.chat.type == "private":
        await query.message.edit_reply_markup(reply_markup=None)
        await query.message.answer(f"✅ Order {order.order_number} approved.")

@router.callback_query(F.data.startswith("reject_rcpt:"))
async def cb_reject_receipt(query: CallbackQuery):
    """Admin rejects payment receipt"""
    if settings.admin_ids and query.from_user.id not in settings.admin_ids:
        try:
            member = await query.bot.get_chat_member(query.message.chat.id, query.from_user.id)
            if member.status not in ["creator", "administrator"]:
                await query.answer("⛔️ You are not authorized to reject this payment.", show_alert=True)
                return
        except Exception:
            await query.answer("⛔️ You are not authorized to reject this payment.", show_alert=True)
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
            await query.answer("Order not found.", show_alert=True)
            return

        order.status = OrderStatus.REJECTED.value
        order.approved_by = admin_name
        order.reject_reason = "Invalid payment proof or unconfirmed transaction"
        await refund_order_wallet_if_needed(session, order, reason=order.reject_reason)
        await restore_order_inventory(session, order.id)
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
        try:
            await send_order_followup_to_customer(
                bot=query.bot,
                session=session,
                order_id=order.id,
                new_status=OrderStatus.REJECTED.value,
                extra_data={"reason": order.reject_reason}
            )
        except Exception as e:
            logger.warning(f"Failed to notify customer about order rejection: {e}")

    await query.answer("❌ Payment rejected and customer notified.")

    if query.message.chat.type == "private":
        await query.message.edit_reply_markup(reply_markup=None)
        await query.message.answer(f"❌ Order {order.order_number} rejected.")

@router.callback_query(F.data.startswith("mark_shipped:"))
async def cb_mark_shipped_by_member(query: CallbackQuery):
    """Marks order as SHIPPED and notifies customer"""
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
            await query.answer("Order not found.", show_alert=True)
            return

        if order.status == OrderStatus.SHIPPED.value:
            await query.answer("This order is already marked as shipped.", show_alert=True)
            return

        # Update order status
        order.status = OrderStatus.SHIPPED.value
        order.shipped_by = member_name
        order.shipped_at = datetime.now(timezone.utc).replace(tzinfo=None)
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
        try:
            await send_order_followup_to_customer(
                bot=query.bot,
                session=session,
                order_id=order.id,
                new_status=OrderStatus.SHIPPED.value
            )
        except Exception as e:
            logger.warning(f"Failed to notify customer about shipment: {e}")

    await query.answer("✅ Order marked as shipped.")

@router.callback_query(F.data.startswith("adm_user_role:"))
async def cb_adm_user_role(query: CallbackQuery):
    """Toggle customer type between RETAIL and WHOLESALE"""
    user_id = int(query.data.split(":")[1])
    async with get_session_context() as session:
        user = await session.get(User, user_id)
        if not user:
            await query.answer("User not found.", show_alert=True)
            return

        # Cycle between RETAIL -> WHOLESALE -> VISITOR -> RETAIL
        if user.customer_type == CustomerType.RETAIL.value:
            new_role = CustomerType.WHOLESALE.value
            role_name = "Wholesale Partner"
            role_msg = "Wholesale tiered pricing is now unlocked across our store! ✨"
        elif user.customer_type == CustomerType.WHOLESALE.value:
            new_role = CustomerType.VISITOR.value
            role_name = "Marketing Visitor / Partner"
            role_msg = "Special partner pricing is unlocked and you earn cash points from all sub-user purchases! ✨"
        else:
            new_role = CustomerType.RETAIL.value
            role_name = "Retail Customer"
            role_msg = "Your account tier is set to standard retail."

        user.customer_type = new_role
        await session.commit()

        await query.answer(f"User tier updated to: {role_name}", show_alert=True)

        if user.telegram_id:
            try:
                notify_txt = (
                    "🔔 <b>Account Tier Updated</b>\n"
                    "━━━━━━━━━━━━━━━━━━━\n"
                    f"Your account status has been updated to <b>«{role_name}»</b>.\n"
                    f"{role_msg}"
                )
                await query.bot.send_message(chat_id=user.telegram_id, text=notify_txt, parse_mode="HTML")
            except Exception:
                pass

@router.callback_query(F.data.startswith("adm_user_wallet:"))
async def cb_adm_user_wallet(query: CallbackQuery):
    """Credit user wallet with $20 USD credit"""
    user_id = int(query.data.split(":")[1])
    async with get_session_context() as session:
        user = await session.get(User, user_id)
        if not user:
            await query.answer("User not found.", show_alert=True)
            return

        charge_cents = 2000  # $20.00 USD
        user.wallet_balance_irr = (user.wallet_balance_irr or 0) + charge_cents
        from app.models.wallet import WalletTransaction, WalletTransactionType
        tx = WalletTransaction(
            user_id=user.id,
            amount_irr=charge_cents,
            balance_after_irr=user.wallet_balance_irr,
            tx_type=WalletTransactionType.DEPOSIT.value,
            description=f"Store credit granted by admin ({query.from_user.full_name})"
        )
        session.add(tx)
        await session.commit()

        new_bal_usd = user.wallet_balance_irr / 100.0
        await query.answer(f"$20.00 USD added to wallet.\nNew balance: ${new_bal_usd:,.2f} USD", show_alert=True)

        if user.telegram_id:
            try:
                await query.bot.send_message(
                    chat_id=user.telegram_id,
                    text=f"🎁 <b>Store Credit Received!</b>\n\n<b>$20.00 USD</b> has been credited to your account.\n💳 Current balance: <b>${new_bal_usd:,.2f} USD</b>",
                    parse_mode="HTML"
                )
            except Exception:
                pass

@router.callback_query(F.data.startswith("adm_user_toggle:"))
async def cb_adm_user_toggle(query: CallbackQuery):
    """Block / Unblock user"""
    user_id = int(query.data.split(":")[1])
    async with get_session_context() as session:
        user = await session.get(User, user_id)
        if not user:
            await query.answer("User not found.", show_alert=True)
            return

        user.is_blocked = not user.is_blocked
        await session.commit()
        status_txt = "Blocked 🚫" if user.is_blocked else "Active 🟢"
        await query.answer(f"User status: {status_txt}", show_alert=True)

@router.callback_query(F.data.startswith("adm_user_info:"))
async def cb_adm_user_info(query: CallbackQuery):
    """Show details of user"""
    user_id = int(query.data.split(":")[1])
    async with get_session_context() as session:
        user = await session.get(User, user_id)
        if not user:
            await query.answer("User not found.", show_alert=True)
            return

        from sqlalchemy import func
        orders_res = await session.execute(
            select(func.count(Order.id), func.coalesce(func.sum(Order.total_amount_irr), 0))
            .where(Order.user_id == user.id, Order.status == OrderStatus.APPROVED.value)
        )
        order_count, total_spent_cents = orders_res.one()
        bal_usd = (user.wallet_balance_irr or 0) / 100.0
        spent_usd = float(total_spent_cents or 0) / 100.0

        info = (
            f"👤 User #{user.id}\n"
            f"Name: {user.full_name}\n"
            f"Phone: {user.phone_number or 'N/A'}\n"
            f"Wallet: ${bal_usd:,.2f} USD\n"
            f"Completed Orders: {order_count}\n"
            f"Total Spent: ${spent_usd:,.2f} USD\n"
            f"Tier: {'Wholesale' if user.customer_type == 'WHOLESALE' else 'Retail'}"
        )
        await query.answer(info, show_alert=True)
