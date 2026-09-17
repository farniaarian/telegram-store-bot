import os
import hmac
import hashlib
import json
import unittest

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///./data/test_crypto.db"

from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from starlette.testclient import TestClient

from app.database import Base
from app.config import settings
from app.models.card import BankCard
from app.models.user import User
from app.models.product import Product, Category
from app.models.order import Order, OrderItem, OrderStatus
from app.services.round_robin import get_next_payment_account
from app.services.crypto_gateway import CryptoGatewayService
from main import app

TEST_DB_URL = "sqlite+aiosqlite:///./data/test_crypto.db"
test_engine = create_async_engine(TEST_DB_URL, echo=False)
TestSession = async_sessionmaker(
    test_engine, expire_on_commit=False, class_=AsyncSession
)


class TestCryptoGatewaySystem(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)

        # Setup test settings
        settings.OXAPAY_API_KEY = "test_oxapay_secret_key_123"
        settings.NOWPAYMENTS_API_KEY = "test_nowpayments_key_456"
        settings.NOWPAYMENTS_IPN_SECRET = "test_ipn_secret_789"
        settings.CRYPTO_GATEWAY_PROVIDER = "OXAPAY"

    async def asyncTearDown(self):
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await test_engine.dispose()

    async def test_crypto_wallet_model_and_round_robin(self):
        """Test BankCard model properties and Round-Robin allocation for CRYPTO_WALLET"""
        async with TestSession() as session:
            wallet1 = BankCard(
                gateway_type="CRYPTO_WALLET",
                currency="USDT",
                bank_name="USDT (TRC-20)",
                cardholder_name="شرکت ولت ۱",
                card_number="TY1234567890ABCDEFTRC20ADDRESS",
                iban="MEMO12345",
                instructions="فقط شبکه ترون",
                is_active=True,
                usage_count=2,
            )
            wallet2 = BankCard(
                gateway_type="CRYPTO_WALLET",
                currency="USDT",
                bank_name="USDT (TON)",
                cardholder_name="شرکت ولت ۲",
                card_number="EQABCDEF1234567890TONADDRESS",
                is_active=True,
                usage_count=0,
            )
            session.add_all([wallet1, wallet2])
            await session.commit()

            # Test formatting
            self.assertEqual(
                wallet1.formatted_card_number, "TY1234567890ABCDEFTRC20ADDRESS"
            )
            self.assertIn("رمزارز", wallet1.gateway_title_fa)

            # Test Round-Robin: should pick wallet2 because usage_count is 0 < 2
            picked = await get_next_payment_account(
                session, gateway_type="CRYPTO_WALLET"
            )
            self.assertIsNotNone(picked)
            self.assertEqual(picked.id, wallet2.id)
            self.assertEqual(picked.usage_count, 1)

    def test_webhook_hmac_signature_verification(self):
        """Test cryptographic HMAC signature validation for OxaPay & NowPayments"""
        payload = b'{"orderId":"ORD-123","status":"Paid","amount":50.0}'

        # 1. OxaPay valid signature
        valid_oxapay_sig = hmac.new(
            settings.OXAPAY_API_KEY.encode("utf-8"), payload, hashlib.sha512
        ).hexdigest()

        self.assertTrue(
            CryptoGatewayService.verify_webhook_signature(
                "OXAPAY", payload, {"HMAC": valid_oxapay_sig}
            )
        )
        # Invalid signature
        self.assertFalse(
            CryptoGatewayService.verify_webhook_signature(
                "OXAPAY", payload, {"HMAC": "invalid_sig_abc"}
            )
        )
        # Missing header
        self.assertFalse(
            CryptoGatewayService.verify_webhook_signature("OXAPAY", payload, {})
        )

        # 2. NowPayments valid signature
        sorted_body = json.dumps(
            json.loads(payload.decode("utf-8")), sort_keys=True, separators=(",", ":")
        )
        valid_np_sig = hmac.new(
            settings.NOWPAYMENTS_IPN_SECRET.encode("utf-8"),
            sorted_body.encode("utf-8"),
            hashlib.sha512,
        ).hexdigest()

        self.assertTrue(
            CryptoGatewayService.verify_webhook_signature(
                "NOWPAYMENTS", payload, {"x-nowpayments-sig": valid_np_sig}
            )
        )
        self.assertFalse(
            CryptoGatewayService.verify_webhook_signature(
                "NOWPAYMENTS", payload, {"x-nowpayments-sig": "fake_sig"}
            )
        )

    async def test_process_webhook_payment_auto_approval_and_inventory(self):
        """Test full webhook processing: auto-approval, stock deduction, and idempotency"""
        async with TestSession() as session:
            # Create user & product
            user = User(
                telegram_id=1234567, full_name="خریدار تستی", username="testuser"
            )
            session.add(user)

            category = Category(name="لوازم", description="gadgets")
            session.add(category)
            await session.flush()

            prod = Product(
                category_id=category.id,
                title="کیف پول سخت افزاری",
                current_price_irr=5000000,
                stock_quantity=10,
                is_active=True,
            )
            session.add(prod)
            await session.flush()

            # Create pending order
            order = Order(
                order_number="ORD-TEST-CRYPTO-999",
                user_id=user.id,
                total_amount_irr=5000000,
                currency="USD",
                total_amount_currency=50.0,
                payment_gateway_type="CRYPTO_WALLET",
                status=OrderStatus.PENDING_PAYMENT.value,
                is_inventory_deducted=False,
            )
            session.add(order)
            await session.flush()

            item = OrderItem(
                order_id=order.id,
                product_id=prod.id,
                product_title=prod.title,
                quantity=2,
                unit_price_irr=2500000,
                total_price_irr=5000000,
            )
            session.add(item)
            await session.commit()

            # Process OxaPay webhook
            webhook_payload = {
                "orderId": "ORD-TEST-CRYPTO-999",
                "status": "Paid",
                "payAmount": 50.0,
                "txID": "0x123abc456def789blockchainhash",
            }

            result = await CryptoGatewayService.process_webhook_payment(
                db=session, payload=webhook_payload, provider="OXAPAY", bot=None
            )

            self.assertTrue(result.get("success"))
            self.assertEqual(result.get("status"), "APPROVED")

            # Check order in DB
            refreshed_order = await session.get(Order, order.id)
            self.assertEqual(refreshed_order.status, OrderStatus.APPROVED.value)
            self.assertEqual(
                refreshed_order.crypto_txid, "0x123abc456def789blockchainhash"
            )
            self.assertEqual(refreshed_order.crypto_amount, 50.0)
            self.assertTrue(refreshed_order.is_inventory_deducted)

            # Check stock deduction
            refreshed_prod = await session.get(Product, prod.id)
            self.assertEqual(refreshed_prod.stock_quantity, 8)  # 10 - 2 = 8

            # Test idempotency (duplicate webhook shouldn't deduct stock again)
            dup_result = await CryptoGatewayService.process_webhook_payment(
                db=session, payload=webhook_payload, provider="OXAPAY", bot=None
            )
            self.assertTrue(dup_result.get("success"))
            self.assertEqual(dup_result.get("message"), "Already approved")
            self.assertEqual(refreshed_prod.stock_quantity, 8)

    def test_api_webhook_endpoint_security(self):
        """Test FastAPI /api/crypto/webhook/{provider} with TestClient"""
        client = TestClient(app)

        # 1. Invalid signature returns 403
        bad_resp = client.post(
            "/api/crypto/webhook/oxapay",
            content=b'{"orderId":"ORD-999","status":"Paid"}',
            headers={"HMAC": "invalid_signature"},
        )
        self.assertEqual(bad_resp.status_code, 403)

        # 2. Valid signature is processed
        payload = b'{"orderId":"ORD-NONEXISTENT","status":"Paid"}'
        valid_sig = hmac.new(
            settings.OXAPAY_API_KEY.encode("utf-8"), payload, hashlib.sha512
        ).hexdigest()

        resp = client.post(
            "/api/crypto/webhook/oxapay", content=payload, headers={"HMAC": valid_sig}
        )
        # Endpoint authenticated, returns JSON response (error because order does not exist in main DB)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertFalse(data["success"])
        self.assertIn("not found", data["error"])
