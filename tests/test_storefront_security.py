import unittest
from fastapi.testclient import TestClient
from sqlalchemy.future import select
from sqlalchemy import delete

from main import app
from app.database import init_db, get_session_context
from app.models.product import Product
from app.models.shipping import ShippingMethod
from app.models.order import Order, OrderItem, OrderStatus
from app.models.card import BankCard
from app.models.review import Review
from app.services.inventory import deduct_order_inventory
from app.utils.security import clear_rate_limits, validate_iranian_phone


class TestStorefrontSecurity(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        clear_rate_limits()

    def tearDown(self):
        clear_rate_limits()

    async def asyncSetUp(self):
        await init_db()
        clear_rate_limits()
        async with get_session_context() as session:
            # Cleanup previous test orders
            await session.execute(delete(OrderItem))
            await session.execute(delete(Order))
            await session.execute(delete(Review))

            # Ensure Shipping Method
            s_res = await session.execute(
                select(ShippingMethod).where(ShippingMethod.is_active == True)
            )
            ship = s_res.scalars().first()
            if not ship:
                ship = ShippingMethod(
                    title="ارسال امن تستی", cost_irr=30000, is_active=True
                )
                session.add(ship)
                await session.flush()
            self.shipping_id = ship.id

            # Ensure Bank Card
            c_res = await session.execute(
                select(BankCard).where(BankCard.is_active == True)
            )
            card = c_res.scalars().first()
            if not card:
                card = BankCard(
                    gateway_type="IRANIAN_CARD",
                    card_number="6037991800001111",
                    cardholder_name="امنیت تست",
                    bank_name="ملی",
                    is_active=True,
                )
                session.add(card)
                await session.flush()
            self.card_id = card.id

            # Ensure Product
            p_res = await session.execute(
                select(Product).where(Product.title == "محصول امنیتی وب‌سایت")
            )
            prod = p_res.scalars().first()
            if not prod:
                prod = Product(
                    title="محصول امنیتی وب‌سایت",
                    current_price_irr=100000,
                    stock_quantity=20,
                    is_active=True,
                )
                session.add(prod)
                await session.flush()
            else:
                prod.stock_quantity = 20
                prod.is_active = True
            self.product_id = prod.id
            await session.commit()

        self.client = TestClient(app)

    async def asyncTearDown(self):
        clear_rate_limits()

    def test_http_security_headers_on_storefront_and_webapp(self):
        """SEC-WEB-01: Verify industry-standard security headers on public storefront and TMA iframe support"""
        # 1. Public Storefront root
        res_store = self.client.get("/")
        self.assertEqual(res_store.status_code, 200)
        self.assertEqual(res_store.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(res_store.headers.get("X-XSS-Protection"), "1; mode=block")
        self.assertEqual(
            res_store.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin"
        )
        self.assertEqual(res_store.headers.get("X-Frame-Options"), "SAMEORIGIN")
        self.assertIn("camera=()", res_store.headers.get("Permissions-Policy", ""))

        # 2. Telegram Mini App route (/webapp) must allow Telegram iframe embedding
        res_webapp = self.client.get("/webapp")
        self.assertEqual(res_webapp.status_code, 200)
        self.assertIn(
            "frame-ancestors", res_webapp.headers.get("Content-Security-Policy", "")
        )
        self.assertIn(
            "telegram.org", res_webapp.headers.get("Content-Security-Policy", "")
        )
        self.assertIsNone(res_webapp.headers.get("X-Frame-Options"))

    def test_phone_validation_utility_and_endpoint(self):
        """SEC-WEB-02: Iranian mobile number validation and normalization"""
        self.assertEqual(validate_iranian_phone("09121112233"), "09121112233")
        self.assertEqual(validate_iranian_phone("+989121112233"), "09121112233")
        self.assertEqual(validate_iranian_phone("00989121112233"), "09121112233")
        self.assertEqual(validate_iranian_phone("9121112233"), "09121112233")
        self.assertEqual(validate_iranian_phone("۰۹۱۲۱۱۱۲۲۳۳"), "09121112233")

        # Invalid formats
        self.assertIsNone(validate_iranian_phone("02188776655"))
        self.assertIsNone(validate_iranian_phone("0912111"))
        self.assertIsNone(validate_iranian_phone("invalid_phone"))

        # Checkout endpoint rejecting invalid phone
        bad_payload = {
            "customer_name": "تستر امنیت",
            "phone": "02188776655",  # Landline instead of mobile
            "address": "تهران",
            "shipping_method_id": self.shipping_id,
            "items": [{"product_id": self.product_id, "quantity": 1}],
        }
        res = self.client.post("/api/store/order", json=bad_payload)
        self.assertEqual(res.status_code, 400)
        self.assertIn("شماره موبایل", res.json()["detail"])

    def test_checkout_quantity_validation(self):
        """SEC-WEB-03: Checkout rejects zero, negative, or unreasonable quantities"""
        # Zero quantity
        res_zero = self.client.post(
            "/api/store/order",
            json={
                "customer_name": "تستر",
                "phone": "09120001122",
                "address": "تهران",
                "shipping_method_id": self.shipping_id,
                "items": [{"product_id": self.product_id, "quantity": 0}],
            },
        )
        self.assertEqual(res_zero.status_code, 400)

        # Negative quantity
        res_neg = self.client.post(
            "/api/store/order",
            json={
                "customer_name": "تستر",
                "phone": "09120001122",
                "address": "تهران",
                "shipping_method_id": self.shipping_id,
                "items": [{"product_id": self.product_id, "quantity": -2}],
            },
        )
        self.assertEqual(res_neg.status_code, 400)

        # Exceeding 100 units limit
        res_over = self.client.post(
            "/api/store/order",
            json={
                "customer_name": "تستر",
                "phone": "09120001122",
                "address": "تهران",
                "shipping_method_id": self.shipping_id,
                "items": [{"product_id": self.product_id, "quantity": 101}],
            },
        )
        self.assertEqual(res_over.status_code, 400)

    def test_stored_xss_sanitization_on_checkout_and_reviews(self):
        """SEC-WEB-04: XSS tags are stripped and sanitized in customer details and reviews"""
        xss_payload = {
            "customer_name": "<script>alert('pwned')</script>علی رضایی",
            "phone": "09123334455",
            "address": "تهران، خیابان ولیعصر <img src=x onerror=alert(1)>",
            "customer_notes": "<iframe src='evil.com'></iframe>لطفاً زنگ نزنید",
            "shipping_method_id": self.shipping_id,
            "items": [{"product_id": self.product_id, "quantity": 1}],
        }
        res = self.client.post("/api/store/order", json=xss_payload)
        self.assertEqual(res.status_code, 200)
        order_num = res.json()["order_number"]

        # Verify sanitized values in tracking page
        res_track = self.client.get(f"/order-track?query={order_num}")
        self.assertEqual(res_track.status_code, 200)
        self.assertNotIn("alert('pwned')", res_track.text)
        self.assertNotIn("onerror=alert", res_track.text)
        self.assertNotIn("<iframe", res_track.text)
        self.assertIn("علی رضایی", res_track.text)

    async def test_guest_review_moderation_queue(self):
        """SEC-WEB-05: Customer reviews submitted via web are set to is_approved=False for admin moderation"""
        review_payload = {
            "product_id": self.product_id,
            "author_name": "کاربر وب منتقد",
            "rating": 5,
            "comment": "غذای بسیار باکیفیتی بود و حیوان خانگی‌ام خیلی دوست داشت.",
        }
        res = self.client.post("/api/store/review", json=review_payload)
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.json()["success"])
        self.assertIn("پس از بررسی", res.json()["message"])

        # Check in DB that review is NOT approved yet
        async with get_session_context() as session:
            rev_res = await session.execute(
                select(Review).where(Review.comment == review_payload["comment"])
            )
            rev = rev_res.scalar_one_or_none()
            self.assertIsNotNone(rev)
            self.assertFalse(rev.is_approved)

    async def test_receipt_upload_security_hardening(self):
        """SEC-WEB-06: Receipt upload verifies magic bytes, status, and rejects non-pending orders"""
        async with get_session_context() as session:
            order = Order(
                order_number="ORD-SEC-RCPT-01",
                user_id=1,
                total_amount_irr=100000,
                status=OrderStatus.SHIPPED.value,  # Already shipped
            )
            session.add(order)
            await session.commit()
            await session.refresh(order)
            order_id = order.id

        # 1. Reject receipt upload for completed/shipped order
        jpeg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF"
        files = {"receipt_image": ("receipt.jpg", jpeg_bytes, "image/jpeg")}
        res_shipped = self.client.post(
            "/api/store/upload-receipt",
            data={"order_id": order_id, "order_number": "ORD-SEC-RCPT-01"},
            files=files,
        )
        self.assertEqual(res_shipped.status_code, 400)
        self.assertIn("وضعیت سفارش نامعتبر است", res_shipped.json()["detail"])

        # 2. Reject malicious executable / script file on pending order
        async with get_session_context() as session:
            o_pending = Order(
                order_number="ORD-SEC-RCPT-02",
                user_id=1,
                total_amount_irr=100000,
                status=OrderStatus.PENDING_PAYMENT.value,
            )
            session.add(o_pending)
            await session.commit()
            await session.refresh(o_pending)
            pending_order_id = o_pending.id

        malicious_bytes = b"<?php system($_GET['cmd']); ?>"
        files_malicious = {
            "receipt_image": ("evil.php", malicious_bytes, "application/x-php")
        }
        res_mal = self.client.post(
            "/api/store/upload-receipt",
            data={"order_id": pending_order_id, "order_number": "ORD-SEC-RCPT-02"},
            files=files_malicious,
        )
        self.assertEqual(res_mal.status_code, 400)
        self.assertIn("تصویر معتبر", res_mal.json()["detail"])

    async def test_idempotent_inventory_deduction_prevents_double_deduction(self):
        """SEC-WEB-07: Storefront order marks is_inventory_deducted=True, preventing double deduction on admin approval"""
        order_payload = {
            "customer_name": "خریدار انبار تستی",
            "phone": "09124445566",
            "address": "تهران",
            "shipping_method_id": self.shipping_id,
            "items": [{"product_id": self.product_id, "quantity": 3}],
        }
        res = self.client.post("/api/store/order", json=order_payload)
        self.assertEqual(res.status_code, 200)
        order_id = res.json()["order_id"]

        # Stock was initial 20, after checkout creation it is 20 - 3 = 17
        async with get_session_context() as session:
            prod = await session.get(Product, self.product_id)
            self.assertEqual(prod.stock_quantity, 17)

            order = await session.get(Order, order_id)
            self.assertTrue(order.is_inventory_deducted)

            # Now simulate admin or supergroup clicking "✅ تایید فیش" which calls deduct_order_inventory
            low_stock = await deduct_order_inventory(session, order_id)
            self.assertEqual(low_stock, [])

            # Stock MUST remain 17 and NOT be deducted again to 14
            await session.refresh(prod)
            self.assertEqual(prod.stock_quantity, 17)

    def test_anti_abuse_rate_limiting_triggers_429(self):
        """SEC-WEB-08: Exceeding checkout rate limit triggers 429 Too Many Requests"""
        payload = {
            "customer_name": "تستر اسپم",
            "phone": "09129990011",
            "address": "تهران",
            "shipping_method_id": self.shipping_id,
            "items": [{"product_id": self.product_id, "quantity": 1}],
        }
        # Send 10 orders (limit is 10 per minute)
        for _ in range(10):
            res = self.client.post("/api/store/order", json=payload)
            self.assertIn(res.status_code, [200, 400])

        # 11th order must be blocked by rate limiter with 429
        res_blocked = self.client.post("/api/store/order", json=payload)
        self.assertEqual(res_blocked.status_code, 429)
        self.assertIn("بیش از حد مجاز", res_blocked.json()["detail"])
