import asyncio
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from main import app
from fastapi.testclient import TestClient
from app.database import init_db, get_session_context, engine, Base
from app.models.coupon import Coupon, DiscountType
from app.models.order import Order, OrderItem, OrderStatus
from app.models.product import Product
from app.models.user import User
from app.services.inventory import deduct_order_inventory, restore_order_inventory
from sqlalchemy import delete

class TestSecurityAndBugAudit(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        await init_db()
        async with get_session_context() as session:
            for model in [OrderItem, Order, Product, Coupon, User]:
                try:
                    await session.execute(delete(model))
                except Exception:
                    pass
            await session.commit()

    async def test_coupon_truthiness_and_discount_calculation(self):
        """Ensure coupon validity tuple doesn't fool truthiness check and discounts calculate properly"""
        async with get_session_context() as session:
            expired_coupon = Coupon(
                code="EXPIRED50",
                discount_type=DiscountType.PERCENTAGE.value,
                discount_value=50.0,
                expires_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1),
                is_active=True
            )
            inactive_coupon = Coupon(
                code="INACTIVE20",
                discount_type=DiscountType.PERCENTAGE.value,
                discount_value=20.0,
                is_active=False
            )
            valid_coupon = Coupon(
                code="SAVE20",
                discount_type=DiscountType.PERCENTAGE.value,
                discount_value=20.0,
                min_order_amount_irr=100000,
                max_discount_amount_irr=30000,
                is_active=True
            )
            session.add_all([expired_coupon, inactive_coupon, valid_coupon])
            await session.commit()

            # Expired
            is_valid, err = expired_coupon.is_valid(200000)
            self.assertFalse(is_valid)
            self.assertIn("مهلت", err)
            self.assertEqual(expired_coupon.calculate_discount(200000), 0)

            # Inactive
            is_valid, err = inactive_coupon.is_valid(200000)
            self.assertFalse(is_valid)
            self.assertIn("غیرفعال", err)
            self.assertEqual(inactive_coupon.calculate_discount(200000), 0)

            # Valid under min amount
            is_valid, err = valid_coupon.is_valid(50000)
            self.assertFalse(is_valid)
            self.assertIn("حداقل مبلغ", err)
            self.assertEqual(valid_coupon.calculate_discount(50000), 0)

            # Valid with cap applied (20% of 200,000 = 40,000 -> capped at 30,000)
            is_valid, err = valid_coupon.is_valid(200000)
            self.assertTrue(is_valid)
            self.assertEqual(valid_coupon.calculate_discount(200000), 30000)

    async def test_order_tracking_exact_match_no_pii_harvesting(self):
        """Ensure search requires exact phone or order number to prevent harvesting other users' orders"""
        async with get_session_context() as session:
            user = User(telegram_id=987654321, username="cust1")
            session.add(user)
            await session.commit()
            await session.refresh(user)

            order1 = Order(
                order_number="ORD-TEST-1001",
                user_id=user.id,
                shipping_phone="09121112233",
                shipping_full_name="Target User A",
                status=OrderStatus.PENDING_PAYMENT.value,
                total_amount_irr=500000
            )
            order2 = Order(
                order_number="ORD-TEST-1002",
                user_id=user.id,
                shipping_phone="09129998877",
                shipping_full_name="Target User B",
                status=OrderStatus.PENDING_PAYMENT.value,
                total_amount_irr=600000
            )
            session.add_all([order1, order2])
            await session.commit()

        with TestClient(app) as client:
            # Searching with partial prefix '0912' must return NO orders
            resp = client.get("/order-track?query=0912")
            self.assertEqual(resp.status_code, 200)
            self.assertNotIn("ORD-TEST-1001", resp.text)
            self.assertNotIn("ORD-TEST-1002", resp.text)

            # Searching with exact phone returns only the target user's order
            resp = client.get("/order-track?query=09121112233")
            self.assertEqual(resp.status_code, 200)
            self.assertIn("ORD-TEST-1001", resp.text)
            self.assertNotIn("ORD-TEST-1002", resp.text)

            # Searching with exact order number returns that order
            resp = client.get("/order-track?query=ORD-TEST-1002")
            self.assertEqual(resp.status_code, 200)
            self.assertIn("ORD-TEST-1002", resp.text)
            self.assertNotIn("ORD-TEST-1001", resp.text)

    async def test_inventory_restore_on_order_cancellation(self):
        """Ensure stock is restored when order is cancelled or rejected"""
        async with get_session_context() as session:
            user = User(telegram_id=987654322, username="cust2")
            product = Product(
                title="Test Inventory Product",
                current_price_irr=100000,
                stock_quantity=10,
                is_active=True
            )
            session.add_all([user, product])
            await session.commit()
            await session.refresh(user)
            await session.refresh(product)

            order = Order(
                order_number="ORD-INV-999",
                user_id=user.id,
                status=OrderStatus.APPROVED.value,
                total_amount_irr=200000,
                shipping_full_name="Inv Customer",
                shipping_phone="09120000000"
            )
            session.add(order)
            await session.commit()
            await session.refresh(order)

            item = OrderItem(
                order_id=order.id,
                product_id=product.id,
                product_title=product.title,
                quantity=3,
                unit_price_irr=100000,
                total_price_irr=300000
            )
            session.add(item)
            await session.commit()

            # Deduct stock
            await deduct_order_inventory(session, order.id)
            await session.refresh(product)
            await session.refresh(order)
            self.assertEqual(product.stock_quantity, 7)
            self.assertTrue(order.is_inventory_deducted)

            # Restore stock
            await restore_order_inventory(session, order.id)
            await session.refresh(product)
            await session.refresh(order)
            self.assertEqual(product.stock_quantity, 10)
            self.assertFalse(order.is_inventory_deducted)

    def test_bank_sms_constant_time_token_check(self):
        """Verify bank sms token authentication works properly and rejects unauthorized requests"""
        with patch("app.web.routes.bank_sms.settings") as mock_settings:
            mock_settings.BANK_SMS_WEBHOOK_SECRET = "super_secret_token_12345"
            mock_settings.BANK_SMS_AUTO_VERIFY_ENABLED = True

            with TestClient(app) as client:
                # Incorrect token
                resp = client.post(
                    "/api/payments/bank-sms-webhook",
                    json={"message": "واریز ۵۰،۰۰۰ تومان"},
                    headers={"X-SMS-Secret": "wrong_secret"}
                )
                self.assertEqual(resp.status_code, 401)

                # Correct token
                resp = client.post(
                    "/api/payments/bank-sms-webhook",
                    json={"message": "واریز ۵۰،۰۰۰ تومان به حساب"},
                    headers={"X-SMS-Secret": "super_secret_token_12345"}
                )
                self.assertEqual(resp.status_code, 200)
