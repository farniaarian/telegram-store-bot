import unittest
from fastapi.testclient import TestClient
from sqlalchemy.future import select
from sqlalchemy import delete

from main import app
from app.database import init_db, get_session_context
from app.models.user import User
from app.models.product import Product
from app.models.shipping import ShippingMethod
from app.models.order import Order, OrderItem
from app.models.coupon import Coupon, DiscountType
from app.models.card import BankCard
from app.models.wallet import WalletTransaction


class TestWebAppOrderResilience(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()
        async with get_session_context() as session:
            # Clean up test orders & users
            await session.execute(delete(OrderItem))
            await session.execute(delete(Order))
            await session.execute(delete(WalletTransaction))
            await session.execute(
                delete(User).where(
                    User.phone_number.in_(["09120000001", "09120000002", "09120000003"])
                )
            )

            # Ensure at least 1 active IRANIAN_CARD
            card_res = await session.execute(
                select(BankCard).where(
                    BankCard.is_active == True, BankCard.gateway_type == "IRANIAN_CARD"
                )
            )
            card = card_res.scalars().first()
            if not card:
                card = BankCard(
                    gateway_type="IRANIAN_CARD",
                    card_number="5022291012345678",
                    cardholder_name="تست حساب",
                    bank_name="بانک پاسارگاد",
                    is_active=True,
                )
                session.add(card)

            # Ensure at least 1 active product
            p_res = await session.execute(
                select(Product).where(Product.is_active == True)
            )
            prod = p_res.scalars().first()
            if not prod:
                prod = Product(
                    title="غذای خشک رویال کنین تست",
                    base_price_usd=20.0,
                    current_price_irr=500000,
                    stock_quantity=100,
                    is_active=True,
                )
                session.add(prod)
                await session.flush()
            elif not prod.current_price_irr:
                prod.current_price_irr = 500000
                await session.flush()
            self.product_id = prod.id

            # Ensure shipping method
            s_res = await session.execute(
                select(ShippingMethod).where(ShippingMethod.is_active == True)
            )
            ship = s_res.scalars().first()
            if not ship:
                ship = ShippingMethod(
                    title="پست پیشتاز", cost_irr=45000, is_active=True
                )
                session.add(ship)
                await session.flush()
            self.shipping_id = ship.id

            # Coupon
            c_res = await session.execute(
                select(Coupon).where(Coupon.code == "TESTDISC10")
            )
            coupon = c_res.scalars().first()
            if not coupon:
                coupon = Coupon(
                    code="TESTDISC10",
                    discount_type=DiscountType.PERCENTAGE.value,
                    discount_value=10.0,
                    is_active=True,
                )
                session.add(coupon)

            await session.commit()

    def test_guest_order_submission_with_none_telegram_id(self):
        """Order created via web/browser without telegram_id must succeed with 200 (not 500)."""
        with TestClient(app) as client:
            payload = {
                "telegram_id": None,
                "customer_name": "سارا محمدی مهمان",
                "phone": "09120000001",
                "address": "تهران، میدان ونک، پلاک ۱۰",
                "postal_code": "1994712345",
                "shipping_method_id": self.shipping_id,
                "items": [{"product_id": self.product_id, "quantity": 1}],
            }
            res = client.post("/api/webapp/order", json=payload)
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertTrue(data["success"])
            self.assertFalse(data["paid_by_wallet"])
            self.assertIn("order_number", data)
            self.assertIn("bank_card", data)
            self.assertIsNotNone(data["bank_card"]["card_number"])

    def test_guest_order_submission_with_zero_telegram_id(self):
        """Order with telegram_id=0 must succeed gracefully."""
        with TestClient(app) as client:
            payload = {
                "telegram_id": 0,
                "customer_name": "امیر حسینی مهمان",
                "phone": "09120000002",
                "address": "شیراز، خیابان زند، کوچه ۱",
                "shipping_method_id": self.shipping_id,
                "items": [{"product_id": self.product_id, "quantity": 2}],
            }
            res = client.post("/api/webapp/order", json=payload)
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertTrue(data["success"])
            self.assertIn("order_id", data)

    def test_order_with_valid_coupon_and_referrer(self):
        """Order with coupon code should apply discount and increment usage count."""
        with TestClient(app) as client:
            payload = {
                "telegram_id": 99887766,
                "customer_name": "محسن رضوانی",
                "phone": "09120000003",
                "address": "اصفهان، چهارباغ عباسی",
                "shipping_method_id": self.shipping_id,
                "coupon_code": "TESTDISC10",
                "items": [{"product_id": self.product_id, "quantity": 1}],
            }
            res = client.post("/api/webapp/order", json=payload)
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertTrue(data["success"])
            self.assertGreater(data["discount_amount"], 0)
            self.assertEqual(
                data["final_total"],
                data["items_total"] - data["discount_amount"] + data["shipping_cost"],
            )

    def test_order_model_telegram_id_property(self):
        """Order.telegram_id should return user.telegram_id without AttributeError."""
        user = User(telegram_id=12345678, full_name="کاربر تست")
        order = Order(order_number="ORD-TEST-001", user=user)
        self.assertEqual(order.telegram_id, 12345678)

        order_no_user = Order(order_number="ORD-TEST-002", user=None)
        self.assertIsNone(order_no_user.telegram_id)

    def test_image_validation_supports_heic_and_standard_formats(self):
        """is_valid_image should properly validate JPEG, PNG, WEBP, GIF, and iOS HEIC."""
        from app.utils.security import is_valid_image

        # JPEG
        self.assertTrue(is_valid_image(b"\xff\xd8\xff\xe0\x00\x10JFIF"))
        # PNG
        self.assertTrue(is_valid_image(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"))
        # WEBP
        self.assertTrue(is_valid_image(b"RIFF\x24\x00\x00\x00WEBPVP8 "))
        # GIF
        self.assertTrue(is_valid_image(b"GIF89a\x01\x00\x01\x00"))
        # iOS HEIC
        self.assertTrue(
            is_valid_image(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic")
        )
        # iOS HEIF mif1
        self.assertTrue(
            is_valid_image(b"\x00\x00\x00\x1cftypmif1\x00\x00\x00\x00mif1heic")
        )
        # Invalid
        self.assertFalse(is_valid_image(b"NOT_AN_IMAGE_FILE"))
        self.assertFalse(is_valid_image(b""))

    def test_receipt_upload_with_authenticated_tg_user_and_heic_photo(self):
        """Simulate real Telegram user uploading iPhone HEIC receipt photo without 500 error."""
        from app.web.auth import get_current_webapp_user
        from io import BytesIO

        # 1. Create order
        with TestClient(app) as client:
            create_payload = {
                "telegram_id": 77665544,
                "customer_name": "سفارش‌دهنده تلگرام",
                "phone": "09120000001",
                "address": "تهران",
                "shipping_method_id": self.shipping_id,
                "items": [{"product_id": self.product_id, "quantity": 1}],
            }
            res = client.post("/api/webapp/order", json=create_payload)
            self.assertEqual(res.status_code, 200)
            order_id = res.json()["order_id"]

            # Mock authenticated Telegram user matching order owner
            app.dependency_overrides[get_current_webapp_user] = lambda: {
                "id": 77665544,
                "first_name": "Ali",
            }
            try:
                # Valid HEIC image simulation
                heic_bytes = (
                    b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 50
                )
                files = {
                    "receipt": ("IMG_1234.HEIC", BytesIO(heic_bytes), "image/heic")
                }
                upload_res = client.post(
                    "/api/webapp/upload-receipt",
                    data={"order_id": order_id},
                    files=files,
                )
                self.assertEqual(upload_res.status_code, 200)
                data = upload_res.json()
                self.assertTrue(data["success"])
                self.assertIn("order_number", data)
            finally:
                app.dependency_overrides.pop(get_current_webapp_user, None)

    def test_receipt_upload_forbidden_for_different_user(self):
        """Uploading receipt for someone else's order must return 403 (not 500)."""
        from app.web.auth import get_current_webapp_user
        from io import BytesIO

        with TestClient(app) as client:
            create_payload = {
                "telegram_id": 11223344,
                "customer_name": "کاربر الف",
                "phone": "09120000001",
                "address": "اصفهان، میدان آزادی",
                "shipping_method_id": self.shipping_id,
                "items": [{"product_id": self.product_id, "quantity": 1}],
            }
            res = client.post("/api/webapp/order", json=create_payload)
            self.assertEqual(res.status_code, 200)
            order_id = res.json()["order_id"]

            # Mock different Telegram user
            app.dependency_overrides[get_current_webapp_user] = lambda: {
                "id": 99999999,
                "first_name": "Attacker",
            }
            try:
                jpg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 30
                upload_res = client.post(
                    "/api/webapp/upload-receipt",
                    data={"order_id": order_id},
                    files={
                        "receipt": ("receipt.jpg", BytesIO(jpg_bytes), "image/jpeg")
                    },
                )
                self.assertEqual(upload_res.status_code, 403)
                self.assertTrue("Access denied" in upload_res.json()["detail"] or "عدم دسترسی" in upload_res.json()["detail"])
            finally:
                app.dependency_overrides.pop(get_current_webapp_user, None)

    def test_webapp_bootstrap_with_redis_cache_hit_returns_200(self):
        """Verify /api/webapp/bootstrap returns 200 and valid JSON when cached in Redis without UnboundLocalError."""
        from unittest.mock import patch, AsyncMock
        mock_cached = {
            "categories": [{"id": 1, "name": "دسته‌بندی تست", "description": ""}],
            "products": [],
            "brands": ["برند الف"],
            "tags": ["تست"],
            "shipping_methods": [],
            "usd_rate": 65000.0,
            "margin_percent": 15.0,
            "fixed_fee": 0.0,
            "eur_rate": 70000.0,
            "active_gateways": ["IRANIAN_CARD"],
        }
        with patch("app.web.routes.webapp.cache_get", AsyncMock(return_value=mock_cached)):
            with TestClient(app) as client:
                res = client.get("/api/webapp/bootstrap")
                self.assertEqual(res.status_code, 200)
                data = res.json()
                self.assertIn("categories", data)
                self.assertEqual(len(data["categories"]), 1)
                self.assertEqual(data["categories"][0]["name"], "دسته‌بندی تست")
                self.assertIn("brands", data)
                self.assertIn("products", data)

