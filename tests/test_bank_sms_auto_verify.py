import os
import unittest
from datetime import datetime, timezone

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///./data/test_sms.db"

from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from starlette.testclient import TestClient

from app.database import Base
from app.config import settings
from app.models.card import BankCard
from app.models.user import User, CustomerType
from app.models.product import Product, Category
from app.models.order import Order, OrderItem, OrderStatus
from app.services.bank_sms_parser import BankSMSParser
from app.services.unique_amount import allocate_unique_payment_delta
from app.services.bank_sms_service import BankSMSService
from main import app

TEST_DB_URL = "sqlite+aiosqlite:///./data/test_sms.db"
test_engine = create_async_engine(TEST_DB_URL, echo=False)
TestSession = async_sessionmaker(test_engine, expire_on_commit=False, class_=AsyncSession)

class TestBankSMSAutoVerify(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)

        settings.BANK_SMS_AUTO_VERIFY_ENABLED = True
        settings.BANK_SMS_WEBHOOK_SECRET = "test-sms-secret-123"
        settings.BANK_SMS_MATCH_WINDOW_MINUTES = 60

    async def asyncTearDown(self):
        async with test_engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await test_engine.dispose()

    def test_bank_sms_parser_melli(self):
        """Test parser with Bank Melli SMS (Rials to Tomans, Card last4, RRN)"""
        sms = (
            "بانک ملی ایران\n"
            "واریز به 603799******1234\n"
            "مبلغ: 5,000,370 ریال\n"
            "موجودی: 25,430,000 ریال\n"
            "1405/06/18-19:45\n"
            "پیگیری: 987654321"
        )
        parsed = BankSMSParser.parse(sms)
        self.assertTrue(parsed.is_deposit)
        self.assertEqual(parsed.amount_toman, 500037)
        self.assertEqual(parsed.amount_rial, 5000370)
        self.assertEqual(parsed.card_last4, "1234")
        self.assertEqual(parsed.reference_id, "987654321")
        self.assertEqual(parsed.bank_name, "بانک ملی ایران")

    def test_bank_sms_parser_blubank(self):
        """Test parser with BluBank SMS (explicit Toman amount)"""
        sms = (
            "واریز 750,054 تومان\n"
            "به حساب سامان / بلو\n"
            "از: علی رضایی\n"
            "موجودی: 1200000 تومان\n"
            "کد پیگیری: BLU12345"
        )
        parsed = BankSMSParser.parse(sms)
        self.assertTrue(parsed.is_deposit)
        self.assertEqual(parsed.amount_toman, 750054)
        self.assertEqual(parsed.reference_id, "BLU12345")
        self.assertEqual(parsed.bank_name, "بلوبانک")

    def test_bank_sms_parser_mellat(self):
        """Test parser with Bank Mellat SMS"""
        sms = (
            "واریز به حساب 1234567890\n"
            "مبلغ 3,200,000 ریال\n"
            "موجودی 12,000,000 ریال\n"
            "پیگیری: 654321\n"
            "بانک ملت"
        )
        parsed = BankSMSParser.parse(sms)
        self.assertTrue(parsed.is_deposit)
        self.assertEqual(parsed.amount_toman, 320000)
        self.assertEqual(parsed.reference_id, "654321")
        self.assertEqual(parsed.bank_name, "بانک ملت")

    def test_bank_sms_parser_debit_rejection(self):
        """Ensure debit/purchase SMS is not classified as deposit"""
        sms = (
            "بانک ملی ایران\n"
            "برداشت از 603799******1234\n"
            "مبلغ: 500,000 ریال\n"
            "خرید اینترنتی\n"
            "پیگیری: 112233"
        )
        parsed = BankSMSParser.parse(sms)
        self.assertFalse(parsed.is_deposit)

    async def test_unique_amount_delta_allocation(self):
        """Test that unique deltas are generated for concurrent orders of same base amount"""
        async with TestSession() as session:
            # Create user
            user = User(telegram_id=1001, full_name="تست کننده")
            session.add(user)
            await session.flush()

            # First order
            delta1 = await allocate_unique_payment_delta(session, base_amount_irr=500000, bank_card_id=1)
            self.assertGreater(delta1, 0)
            order1 = Order(
                order_number="ORD-TEST-001",
                user_id=user.id,
                bank_card_id=1,
                total_amount_irr=500000 + delta1,
                payment_delta_irr=delta1,
                status=OrderStatus.PENDING_PAYMENT.value
            )
            session.add(order1)
            await session.commit()

            # Second order with same base amount
            delta2 = await allocate_unique_payment_delta(session, base_amount_irr=500000, bank_card_id=1)
            self.assertGreater(delta2, 0)
            self.assertNotEqual(delta1, delta2)

    async def test_bank_sms_service_matching_and_auto_approval(self):
        """Test complete flow: matching pending order, auto-approving, and deducting stock"""
        async with TestSession() as session:
            # Create user & bank card
            user = User(telegram_id=2002, full_name="سارا حسینی")
            card = BankCard(
                gateway_type="IRANIAN_CARD",
                currency="IRT",
                bank_name="بانک ملی",
                cardholder_name="فروشگاه تست",
                card_number="6037991812341234"
            )
            cat = Category(name="تستی")
            session.add_all([user, card, cat])
            await session.flush()

            prod = Product(
                title="هدفون بلوتوثی",
                category_id=cat.id,
                stock_quantity=10,
                current_price_irr=500000
            )
            session.add(prod)
            await session.flush()

            order = Order(
                order_number="ORD-AUTO-SMS-1",
                user_id=user.id,
                bank_card_id=card.id,
                total_amount_irr=500037,
                payment_delta_irr=37,
                items_total_irr=500000,
                payment_gateway_type="IRANIAN_CARD",
                payment_account_identifier=card.card_number,
                status=OrderStatus.PENDING_PAYMENT.value,
                is_inventory_deducted=False
            )
            session.add(order)
            await session.flush()

            oi = OrderItem(
                order_id=order.id,
                product_id=prod.id,
                product_title=prod.title,
                quantity=2,
                unit_price_irr=250000,
                total_price_irr=500000
            )
            session.add(oi)
            await session.commit()

            order_id = order.id
            prod_id = prod.id

        # Send Bank SMS matching 500,037 Tomans
        sms_text = (
            "بانک ملی ایران\n"
            "واریز به 603799******1234\n"
            "مبلغ: 5,000,370 ریال\n"
            "موجودی: 10,000,000 ریال\n"
            "پیگیری: 99887766"
        )

        async with TestSession() as session:
            result = await BankSMSService.process_incoming_sms(
                raw_text=sms_text,
                sender="Bank Melli",
                db=session,
                bot=None
            )

        self.assertTrue(result["success"])
        self.assertTrue(result["matched"])
        self.assertEqual(result["order_number"], "ORD-AUTO-SMS-1")

        # Verify DB state
        async with TestSession() as session:
            up_order = await session.get(Order, order_id)
            self.assertEqual(up_order.status, OrderStatus.APPROVED.value)
            self.assertIn("پیامک خودکار", up_order.approved_by)
            self.assertEqual(up_order.tracking_code, "99887766")
            self.assertTrue(up_order.is_inventory_deducted)

            up_prod = await session.get(Product, prod_id)
            self.assertEqual(up_prod.stock_quantity, 8)  # 10 - 2

    def test_bank_sms_webhook_authentication(self):
        """Test webhook endpoint security token validation"""
        client = TestClient(app)

        # 1. No auth -> 401
        res = client.post("/api/payments/bank-sms-webhook", json={"message": "واریز 10000 ریال"})
        self.assertEqual(res.status_code, 401)

        # 2. Invalid secret -> 401
        res = client.post(
            "/api/payments/bank-sms-webhook",
            json={"message": "واریز 10000 ریال"},
            headers={"X-SMS-Secret": "wrong_secret"}
        )
        self.assertEqual(res.status_code, 401)

        # 3. Valid secret -> 200
        res = client.post(
            "/api/payments/bank-sms-webhook",
            json={"message": "واریز 10000 ریال", "sender": "بانک ملی"},
            headers={"X-SMS-Secret": "test-sms-secret-123"}
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data["success"])
