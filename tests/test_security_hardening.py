import unittest
from fastapi.testclient import TestClient
from main import app
from app.database import get_session_context
from app.models.user import User, CustomerType
from app.models.product import Product
from app.models.order import Order, OrderStatus
from app.models.shipping import ShippingMethod
from app.models.wallet import WalletTransaction, WalletTransactionType
from app.services.gamification import refund_order_wallet_if_needed
from app.utils.security import is_valid_image
from app.web.auth import get_current_webapp_user


class TestSecurityHardening(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        async with get_session_context() as session:
            # Create test user with wallet balance
            self.tg_id = 9911223344
            u = User(
                telegram_id=self.tg_id,
                full_name="کاربر تستی امنیت",
                phone_number="09121112233",
                wallet_balance_irr=500000,
                customer_type=str(CustomerType.RETAIL),
            )
            session.add(u)

            # Create test shipping method
            sm = ShippingMethod(title="ارسال امن", cost_irr=25000, is_active=True)
            session.add(sm)

            # Create test product
            prod = Product(
                title="غذای خشک تستی امنیت",
                current_price_irr=150000,
                stock_quantity=10,
                is_active=True,
            )
            session.add(prod)
            await session.commit()
            await session.refresh(u)
            await session.refresh(sm)
            await session.refresh(prod)
            self.user_id = u.id
            self.shipping_id = sm.id
            self.product_id = prod.id

    async def asyncTearDown(self):
        async with get_session_context() as session:
            u = await session.get(User, self.user_id)
            if u:
                await session.delete(u)
            sm = await session.get(ShippingMethod, self.shipping_id)
            if sm:
                await session.delete(sm)
            p = await session.get(Product, self.product_id)
            if p:
                await session.delete(p)
            await session.commit()

    def test_unauthenticated_wallet_deduction_rejected(self):
        """SEC-01: An attacker supplying someone else's telegram_id cannot spend their wallet balance without valid TMA auth."""
        with TestClient(app) as client:
            payload = {
                "telegram_id": self.tg_id,
                "customer_name": "مهاجم ناشناس",
                "phone": "09999999999",
                "address": "آدرس فیک",
                "postal_code": "1111111111",
                "shipping_method_id": self.shipping_id,
                "currency": "IRT",
                "use_wallet": True,
                "items": [{"product_id": self.product_id, "quantity": 1}],
            }
            # No Authorization: tma header provided
            res = client.post("/api/webapp/order", json=payload)
            self.assertEqual(res.status_code, 401)
            self.assertIn("کیف پول", res.json()["detail"])

    def test_profile_update_idor_rejected_when_telegram_mismatched(self):
        """SEC-02: User cannot spoof another telegram_id if authenticated under a different identity or unauthenticated."""
        with TestClient(app) as client:
            # 1. Unauthenticated -> 401
            res = client.post(
                "/api/webapp/profile",
                json={"telegram_id": 12345, "full_name": "نامعتبر"},
            )
            self.assertEqual(res.status_code, 401)

            # 2. Authenticated with mismatch -> 403
            app.dependency_overrides[get_current_webapp_user] = lambda: {
                "id": 99999,
                "first_name": "Test",
            }
            try:
                res2 = client.post(
                    "/api/webapp/profile",
                    json={"telegram_id": 12345, "full_name": "نامعتبر"},
                )
                self.assertEqual(res2.status_code, 403)
            finally:
                app.dependency_overrides.clear()

    def test_is_valid_image_magic_bytes(self):
        """SEC-05: Ensure magic bytes validator correctly identifies images and blocks arbitrary scripts/executables."""
        # Valid JPEG
        jpeg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF"
        self.assertTrue(is_valid_image(jpeg_bytes))

        # Valid PNG
        png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
        self.assertTrue(is_valid_image(png_bytes))

        # Valid WEBP
        webp_bytes = b"RIFF\x20\x00\x00\x00WEBPVP8 "
        self.assertTrue(is_valid_image(webp_bytes))

        # Malicious / Script file
        malicious_bytes = b"<?php echo 'malicious code'; ?>"
        self.assertFalse(is_valid_image(malicious_bytes))

        exe_bytes = b"MZ\x90\x00\x03\x00\x00\x00"
        self.assertFalse(is_valid_image(exe_bytes))

    async def test_wallet_refund_on_order_rejection(self):
        """SEC-07: Ensure wallet balance is refunded and WalletTransaction is recorded upon order rejection."""
        async with get_session_context() as session:
            # Create an order with wallet payment
            order = Order(
                order_number="ORD-SEC-TEST01",
                user_id=self.user_id,
                total_amount_irr=200000,
                wallet_paid_amount_irr=100000,
                status=OrderStatus.PENDING_APPROVAL.value,
            )
            session.add(order)
            await session.commit()
            await session.refresh(order)

            # User initial wallet was 500,000
            user = await session.get(User, self.user_id)
            init_wallet = user.wallet_balance_irr

            # Trigger refund helper
            refunded = await refund_order_wallet_if_needed(
                session, order, reason="فیش واریزی ناخوانا"
            )
            self.assertTrue(refunded)
            await session.commit()

            # Verify balance updated
            await session.refresh(user)
            self.assertEqual(user.wallet_balance_irr, init_wallet + 100000)
            self.assertEqual(order.wallet_paid_amount_irr, 0)

            # Verify transaction record exists
            tx_res = await session.execute(
                WalletTransaction.__table__.select().where(
                    WalletTransaction.order_id == order.id
                )
            )
            tx_row = tx_res.first()
            self.assertIsNotNone(tx_row)
            self.assertEqual(tx_row.amount_irr, 100000)
            self.assertEqual(
                tx_row.transaction_type, WalletTransactionType.ORDER_REFUND.value
            )
