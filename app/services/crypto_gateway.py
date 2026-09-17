import hmac
import hashlib
import json
import logging
from typing import Optional, Dict, Any
from datetime import datetime, timezone
import httpx
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from aiogram import Bot

from app.config import settings
from app.models.order import Order, OrderStatus
from app.models.product import Product, ProductVariation
from app.services.reporting import send_new_order_alert

logger = logging.getLogger("store_bot.crypto_gateway")


class CryptoGatewayService:
    @staticmethod
    def is_automated_gateway_enabled() -> bool:
        """Check if an automated crypto gateway provider is configured with credentials."""
        provider = (settings.CRYPTO_GATEWAY_PROVIDER or "").upper()
        if provider == "OXAPAY" and settings.OXAPAY_API_KEY:
            return True
        if provider == "NOWPAYMENTS" and settings.NOWPAYMENTS_API_KEY:
            return True
        return False

    @staticmethod
    async def create_invoice(
        order_number: str,
        amount: float,
        currency: str = "USD",
        description: str = "",
        callback_url: str = "",
        return_url: str = "",
    ) -> Dict[str, Any]:
        """
        Create a crypto invoice on the active automated provider (OxaPay / NowPayments).
        Returns a dictionary with 'success', 'pay_url', 'track_id', and 'provider'.
        """
        provider = (settings.CRYPTO_GATEWAY_PROVIDER or "OXAPAY").upper()

        if provider == "OXAPAY":
            api_key = settings.OXAPAY_API_KEY
            if not api_key:
                return {"success": False, "error": "کلید درگاه OxaPay تنظیم نشده است."}

            url = "https://api.oxapay.com/merchants/request"
            payload = {
                "merchant": api_key,
                "amount": float(amount),
                "currency": currency.upper(),
                "orderId": order_number,
                "description": description or f"Order {order_number}",
                "callbackUrl": callback_url,
                "returnUrl": return_url,
                "feePaidByPayer": 1,
            }

            try:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.post(url, json=payload)
                    data = resp.json()
                    if data.get("result") == 100 and data.get("payLink"):
                        return {
                            "success": True,
                            "pay_url": data["payLink"],
                            "track_id": str(data.get("trackId", "")),
                            "provider": "OXAPAY",
                        }
                    else:
                        err_msg = data.get("message") or str(data)
                        logger.error(f"OxaPay API error: {err_msg}")
                        return {"success": False, "error": err_msg}
            except Exception as e:
                logger.error(f"Exception creating OxaPay invoice: {e}")
                return {"success": False, "error": str(e)}

        elif provider == "NOWPAYMENTS":
            api_key = settings.NOWPAYMENTS_API_KEY
            if not api_key:
                return {
                    "success": False,
                    "error": "کلید درگاه NowPayments تنظیم نشده است.",
                }

            url = "https://api.nowpayments.io/v1/invoice"
            headers = {"x-api-key": api_key, "Content-Type": "application/json"}
            payload = {
                "price_amount": float(amount),
                "price_currency": currency.lower(),
                "order_id": order_number,
                "order_description": description or f"Order {order_number}",
                "ipn_callback_url": callback_url,
                "success_url": return_url,
            }

            try:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.post(url, headers=headers, json=payload)
                    data = resp.json()
                    invoice_url = data.get("invoice_url")
                    if invoice_url:
                        return {
                            "success": True,
                            "pay_url": invoice_url,
                            "track_id": str(data.get("id", "")),
                            "provider": "NOWPAYMENTS",
                        }
                    else:
                        err_msg = data.get("message") or str(data)
                        logger.error(f"NowPayments API error: {err_msg}")
                        return {"success": False, "error": err_msg}
            except Exception as e:
                logger.error(f"Exception creating NowPayments invoice: {e}")
                return {"success": False, "error": str(e)}

        return {"success": False, "error": f"درگاه نامعتبر: {provider}"}

    @staticmethod
    def verify_webhook_signature(
        provider: str, raw_body: bytes, headers: Dict[str, str]
    ) -> bool:
        """
        Verify incoming webhook signature (HMAC-SHA512) for tamper prevention.
        """
        provider = provider.upper()
        if provider == "OXAPAY":
            secret = settings.OXAPAY_API_KEY
            if not secret:
                return False
            # Check HMAC header (OxaPay sends 'HMAC' or 'hmac')
            sig = headers.get("hmac") or headers.get("HMAC")
            if not sig:
                return False
            expected = hmac.new(
                secret.encode("utf-8"), raw_body, hashlib.sha512
            ).hexdigest()
            return hmac.compare_digest(sig.lower(), expected.lower())

        elif provider == "NOWPAYMENTS":
            secret = settings.NOWPAYMENTS_IPN_SECRET or settings.NOWPAYMENTS_API_KEY
            if not secret:
                return False
            sig = headers.get("x-nowpayments-sig")
            if not sig:
                return False

            try:
                data = json.loads(raw_body.decode("utf-8"))
                sorted_json = json.dumps(data, sort_keys=True, separators=(",", ":"))
                expected = hmac.new(
                    secret.encode("utf-8"), sorted_json.encode("utf-8"), hashlib.sha512
                ).hexdigest()
                return hmac.compare_digest(sig.lower(), expected.lower())
            except Exception as e:
                logger.error(f"Failed to verify NowPayments signature: {e}")
                return False

        return False

    @staticmethod
    async def process_webhook_payment(
        db: AsyncSession,
        payload: Dict[str, Any],
        provider: str,
        bot: Optional[Bot] = None,
    ) -> Dict[str, Any]:
        """
        Process a verified webhook callback:
        - Check status
        - Transition order to APPROVED
        - Deduct inventory
        - Alert user & admin
        """
        provider = provider.upper()
        order_number = None
        is_paid = False
        tx_id = ""
        amount = 0.0

        if provider == "OXAPAY":
            order_number = str(payload.get("orderId") or payload.get("order_id") or "")
            st = str(payload.get("status") or "").lower()
            if st in ["paid", "complete"]:
                is_paid = True
            tx_id = str(payload.get("txID") or payload.get("trackId") or "")
            amount = float(payload.get("amount") or payload.get("payAmount") or 0.0)

        elif provider == "NOWPAYMENTS":
            order_number = str(payload.get("order_id") or "")
            st = str(payload.get("payment_status") or "").lower()
            if st in ["finished", "confirmed"]:
                is_paid = True
            tx_id = str(payload.get("payment_id") or "")
            amount = float(
                payload.get("price_amount") or payload.get("pay_amount") or 0.0
            )

        if not order_number:
            return {"success": False, "error": "Order number missing in webhook"}

        # Find order in DB
        res = await db.execute(
            select(Order)
            .options(selectinload(Order.items), selectinload(Order.user))
            .where(Order.order_number == order_number)
        )
        order = res.scalar_one_or_none()

        if not order:
            logger.warning(f"Crypto webhook received for unknown order: {order_number}")
            return {"success": False, "error": f"Order {order_number} not found"}

        if not is_paid:
            logger.info(
                f"Crypto webhook order {order_number} status not paid: {payload.get('status') or payload.get('payment_status')}"
            )
            return {"success": True, "message": "Status recorded (not paid yet)"}

        # If already approved or shipped, avoid duplicate processing
        if order.status in [
            OrderStatus.APPROVED.value,
            OrderStatus.PROCESSING.value,
            OrderStatus.SHIPPED.value,
        ]:
            logger.info(
                f"Order {order_number} already approved. Skipping duplicate webhook."
            )
            return {"success": True, "message": "Already approved"}

        # Approve order
        order.status = OrderStatus.APPROVED.value
        order.approved_by = f"درگاه خودکار {provider}"
        order.approved_at = datetime.now(timezone.utc).replace(tzinfo=None)
        order.payment_gateway_type = "CRYPTO_AUTOMATED"
        if tx_id:
            order.crypto_txid = tx_id
        if amount > 0:
            order.crypto_amount = amount

        # Deduct stock if not already deducted
        if not order.is_inventory_deducted:
            for item in order.items:
                if item.variation_id:
                    v_obj = await db.get(ProductVariation, item.variation_id)
                    if v_obj:
                        v_obj.stock_quantity = max(
                            0, (v_obj.stock_quantity or 0) - item.quantity
                        )
                elif item.product_id:
                    p_obj = await db.get(Product, item.product_id)
                    if p_obj:
                        p_obj.stock_quantity = max(
                            0, (p_obj.stock_quantity or 0) - item.quantity
                        )
            order.is_inventory_deducted = True

        await db.commit()
        logger.info(
            f"Order {order_number} automatically approved via {provider} crypto payment!"
        )

        # Notify customer via Telegram
        if bot and order.user and order.user.telegram_id:
            try:
                success_msg = (
                    f"✅ <b>پرداخت رمزارز شما تایید شد!</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━\n"
                    f"📦 شماره سفارش: <code>{order.order_number}</code>\n"
                    f"💎 شناسه تراکنش: <code>{tx_id or 'تایید آنی'}</code>\n"
                    f"✨ پرداخت شما با موفقیت در شبکه بلاک‌چین تایید شد و سفارش وارد مرحله آماده‌سازی و ارسال گردید.\n\n"
                    f"از خرید و اعتماد شما سپاسگزاریم! 🛍"
                )
                await bot.send_message(
                    chat_id=order.user.telegram_id, text=success_msg, parse_mode="HTML"
                )
            except Exception as e:
                logger.warning(
                    f"Could not send telegram confirmation to user {order.user.telegram_id}: {e}"
                )

        # Send alert to supergroup
        if bot:
            try:
                await send_new_order_alert(bot, db, order.id)
            except Exception as e:
                logger.warning(
                    f"Could not send supergroup alert for crypto order {order.id}: {e}"
                )

        return {
            "success": True,
            "order_number": order.order_number,
            "status": "APPROVED",
        }
