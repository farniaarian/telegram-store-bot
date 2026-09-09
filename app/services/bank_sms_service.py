import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any, List
from aiogram import Bot
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from sqlalchemy import func

from app.config import settings
from app.models.order import Order, OrderStatus
from app.models.user import User
from app.models.wallet import WalletTransaction, WalletTransactionType
from app.services.bank_sms_parser import BankSMSParser, ParsedBankSMS
from app.services.inventory import deduct_order_inventory
from app.services.reporting import (
    update_receipt_status_in_group,
    send_low_stock_alert,
    send_active_order_card,
    get_supergroup_config
)
from app.services.order_followup import send_order_followup_to_customer
from app.services.gamification import award_loyalty_points
from app.services.currency import get_setting_value

logger = logging.getLogger("store_bot.bank_sms")

class BankSMSService:
    """
    Automated verification engine for Iranian bank deposit SMS.
    Matches incoming bank transfer SMS with pending card-to-card orders,
    auto-approves the order, deducts stock, and sends real-time confirmations.
    """

    @classmethod
    async def process_incoming_sms(
        cls,
        raw_text: str,
        sender: str = "",
        db: Optional[AsyncSession] = None,
        bot: Optional[Bot] = None
    ) -> Dict[str, Any]:
        """
        Parse raw incoming SMS and attempt to match and auto-approve a pending order.
        """
        if not raw_text or not raw_text.strip():
            return {"success": False, "reason": "Empty SMS body"}

        parsed = BankSMSParser.parse(raw_text, sender)
        if not parsed.is_deposit or parsed.amount_toman <= 0:
            logger.info(f"SMS ignored (not deposit or 0 amount): {raw_text[:60]}")
            return {
                "success": False,
                "reason": "Not an incoming deposit transaction or amount not recognized",
                "parsed": parsed.to_dict()
            }

        if not db:
            return {"success": True, "matched": False, "reason": "No db session provided", "parsed": parsed.to_dict()}

        window_minutes = getattr(settings, "BANK_SMS_MATCH_WINDOW_MINUTES", 60)
        cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=window_minutes)

        # Query all pending card orders created within the match window
        query = (
            select(Order)
            .options(selectinload(Order.items), selectinload(Order.user), selectinload(Order.bank_card))
            .where(
                Order.status.in_([OrderStatus.PENDING_PAYMENT.value, OrderStatus.PENDING_APPROVAL.value]),
                Order.payment_gateway_type == "IRANIAN_CARD",
                Order.created_at >= cutoff
            )
            .order_by(Order.id.desc())
        )
        res = await db.execute(query)
        pending_orders: List[Order] = res.scalars().all()

        matched_order: Optional[Order] = None

        # 1. Exact Match: total_amount_irr == parsed.amount_toman
        candidates = [o for o in pending_orders if o.total_amount_irr == parsed.amount_toman]
        if len(candidates) == 1:
            matched_order = candidates[0]
        elif len(candidates) > 1:
            # If multiple orders match exact amount, check card last4 digits if available
            if parsed.card_last4:
                card_matches = [
                    o for o in candidates
                    if o.bank_card and (o.bank_card.card_number or "").endswith(parsed.card_last4)
                ]
                if len(card_matches) == 1:
                    matched_order = card_matches[0]
                elif card_matches:
                    matched_order = card_matches[0]
            if not matched_order:
                # Pick the earliest pending candidate
                matched_order = candidates[-1]

        # 2. Fallback Match: Customer might have paid base price without unique delta
        if not matched_order:
            base_candidates = [
                o for o in pending_orders
                if (o.total_amount_irr - (o.payment_delta_irr or 0)) == parsed.amount_toman
            ]
            if len(base_candidates) == 1:
                matched_order = base_candidates[0]
            elif len(base_candidates) > 1 and parsed.card_last4:
                card_matches = [
                    o for o in base_candidates
                    if o.bank_card and (o.bank_card.card_number or "").endswith(parsed.card_last4)
                ]
                if len(card_matches) == 1:
                    matched_order = card_matches[0]

        # If order matched, auto-approve it!
        if matched_order:
            admin_tag = f"پیامک خودکار {parsed.bank_name or 'بانک'}"
            matched_order.status = OrderStatus.APPROVED.value
            matched_order.approved_by = admin_tag
            matched_order.approved_at = datetime.now(timezone.utc).replace(tzinfo=None)
            if parsed.reference_id and not matched_order.tracking_code:
                matched_order.tracking_code = parsed.reference_id

            await db.commit()
            logger.info(f"Order {matched_order.order_number} auto-approved via Bank SMS for {parsed.amount_toman:,.0f} Toman!")

            # Deduct inventory & get low stock alerts
            low_stock_prods = await deduct_order_inventory(db, matched_order.id)

            # Award loyalty points
            try:
                await award_loyalty_points(db, matched_order.id)
            except Exception as e:
                logger.warning(f"Failed to award loyalty points for SMS order {matched_order.id}: {e}")

            # Award affiliate reward if applicable
            if matched_order.user and matched_order.user.referrer_id:
                try:
                    count_res = await db.execute(
                        select(func.count(Order.id)).where(
                            Order.user_id == matched_order.user.id,
                            Order.status.in_([OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value])
                        )
                    )
                    approved_count = count_res.scalar() or 0
                    n_pct = float(await get_setting_value(db, "referral_reward_percent", str(settings.DEFAULT_REFERRAL_REWARD_PERCENT)))
                    m_lim = int(await get_setting_value(db, "referral_order_limit", str(settings.DEFAULT_REFERRAL_ORDER_LIMIT)))
                    if approved_count <= m_lim:
                        reward_irr = int(matched_order.items_total_irr * (n_pct / 100.0))
                        if reward_irr > 0:
                            referrer = await db.get(User, matched_order.user.referrer_id)
                            if referrer:
                                referrer.wallet_balance_irr = (referrer.wallet_balance_irr or 0) + reward_irr
                                w_tx = WalletTransaction(
                                    user_id=referrer.id,
                                    amount_irr=reward_irr,
                                    balance_after_irr=referrer.wallet_balance_irr,
                                    tx_type=WalletTransactionType.AFFILIATE_REWARD.value,
                                    order_id=matched_order.id,
                                    description=f"پاداش معرفی ({n_pct}٪ از سفارش {matched_order.order_number})"
                                )
                                db.add(w_tx)
                                await db.commit()
                                if bot and referrer.telegram_id:
                                    try:
                                        await bot.send_message(
                                            chat_id=referrer.telegram_id,
                                            text=(
                                                f"🎁 <b>پاداش معرفی به کیف پول شما واریز شد!</b>\n"
                                                f"مبلغ: {reward_irr:,.0f} تومان\n"
                                                f"سفارش: <code>{matched_order.order_number}</code>"
                                            ),
                                            parse_mode="HTML"
                                        )
                                    except Exception:
                                        pass
                except Exception as e:
                    logger.error(f"Error calculating affiliate reward: {e}")

            # Notify customer on Telegram
            if bot and matched_order.user and matched_order.user.telegram_id:
                try:
                    ref_text = f"\n🔖 کد پیگیری بانک: <code>{parsed.reference_id}</code>" if parsed.reference_id else ""
                    cust_msg = (
                        f"⚡ <b>پرداخت کارت‌به‌کارت شما تایید شد!</b>\n"
                        f"━━━━━━━━━━━━━━━━━━━\n"
                        f"📦 شماره سفارش: <code>{matched_order.order_number}</code>\n"
                        f"💰 مبلغ واریز: <b>{parsed.amount_toman:,.0f} تومان</b>\n"
                        f"🏦 بانک: <b>{parsed.bank_name or 'بانک مبدا'}</b>{ref_text}\n\n"
                        f"✨ واریزی شما با موفقیت از طریق پیامک بانک شناسایی و سفارش شما وارد مرحله آماده‌سازی و ارسال شد.\n\n"
                        f"از خرید و اعتماد شما بسیار سپاسگزاریم! 🛍"
                    )
                    await bot.send_message(chat_id=matched_order.user.telegram_id, text=cust_msg, parse_mode="HTML")
                except Exception as e:
                    logger.warning(f"Could not notify customer about SMS auto-approval: {e}")

            # Update topic message in Supergroup & send to Active Orders
            if bot:
                try:
                    await update_receipt_status_in_group(
                        bot=bot,
                        session=db,
                        order=matched_order,
                        new_status=OrderStatus.APPROVED,
                        admin_name=admin_tag
                    )
                    await send_active_order_card(bot, db, matched_order.id)
                    for p in low_stock_prods:
                        await send_low_stock_alert(bot, db, p)
                except Exception as e:
                    logger.warning(f"Could not update Supergroup for SMS order {matched_order.id}: {e}")

            return {
                "success": True,
                "matched": True,
                "order_number": matched_order.order_number,
                "order_id": matched_order.id,
                "parsed": parsed.to_dict()
            }

        # If NOT matched with any pending order, alert supergroup so money is not lost
        if bot:
            try:
                conf = await get_supergroup_config(db)
                supergroup_id = conf.get("supergroup_id")
                topic_id = conf.get("topic_receipts_id")
                if supergroup_id:
                    ref_info = f"\n🔖 کد پیگیری: <code>{parsed.reference_id}</code>" if parsed.reference_id else ""
                    card_info = f"\n💳 ۴ رقم کارت: <code>{parsed.card_last4}</code>" if parsed.card_last4 else ""
                    alert_text = (
                        f"⚠️ <b>پیامک واریزی بانک دریافت شد (بدون سفارش منطبق)</b>\n"
                        f"━━━━━━━━━━━━━━━━━━━\n"
                        f"💰 مبلغ واریز: <b>{parsed.amount_toman:,.0f} تومان</b>\n"
                        f"🏦 بانک: <b>{parsed.bank_name or 'نامشخص'}</b>{card_info}{ref_info}\n"
                        f"<i>(این واریزی با هیچ سفارش معلقی در {window_minutes} دقیقه اخیر تطبیق نیافت. لطفاً در صورت ارسال دستی فیش توسط مشتری، آن را بررسی فرمایید.)</i>"
                    )
                    kwargs = {"chat_id": supergroup_id, "text": alert_text, "parse_mode": "HTML"}
                    if topic_id:
                        kwargs["message_thread_id"] = topic_id
                    await bot.send_message(**kwargs)
            except Exception as e:
                logger.warning(f"Could not alert supergroup of unmatched bank SMS: {e}")

        return {
            "success": True,
            "matched": False,
            "reason": f"No pending order matched amount {parsed.amount_toman:,.0f} Toman in last {window_minutes} min",
            "parsed": parsed.to_dict()
        }
