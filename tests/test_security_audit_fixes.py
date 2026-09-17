import unittest
import html
from io import BytesIO
from unittest.mock import patch, AsyncMock
from fastapi.testclient import TestClient
from sqlalchemy import delete

from main import app
from app.database import init_db, get_session_context
from app.models.user import User
from app.models.order import Order, OrderStatus
from app.models.product import Product
from app.models.shipping import ShippingMethod
from app.web.auth import get_current_webapp_user


class TestSecurityAuditFixes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()
        async with get_session_context() as session:
            for model in [Order, User, ShippingMethod, Product]:
                try:
                    await session.execute(delete(model))
                except Exception:
                    pass
            await session.commit()
            # Create a test user
            u = User(
                telegram_id=123456789,
                username="test_victim",
                full_name="علی علوی",
                phone_number="09121112233",
                address="تهران، خ آزادی، پلاک ۱۰",
                postal_code="1234567890",
                wallet_balance_irr=5000000,
            )
            session.add(u)

            # Create test shipping method and product
            ship = ShippingMethod(title="پست پیشتاز", cost_irr=50000, is_active=True)
            session.add(ship)
            p = Product(title="محصول تستی", current_price_irr=100000, stock_quantity=10)
            session.add(p)
            await session.commit()
            await session.refresh(u)
            await session.refresh(ship)
            await session.refresh(p)

            order = Order(
                order_number="ORD-SEC-001",
                user_id=u.id,
                total_amount_irr=150000,
                status=OrderStatus.PENDING_PAYMENT.value,
                payment_gateway_type="IRANIAN_CARD",
            )
            session.add(order)
            await session.commit()
            await session.refresh(order)

            self.user_id = u.id
            self.telegram_id = u.telegram_id
            self.order_id = order.id

    async def asyncTearDown(self):
        app.dependency_overrides.clear()

    def test_webapp_bootstrap_does_not_leak_profile_to_unauthenticated_requests(self):
        """Passing ?telegram_id=... without initData must NOT expose private user details."""
        with TestClient(app) as client:
            res = client.get(f"/api/webapp/bootstrap?telegram_id={self.telegram_id}")
            self.assertEqual(res.status_code, 200)
            data = res.json()
            user_info = data.get("user", {})
            # Private data must NOT be revealed
            self.assertEqual(user_info.get("full_name"), "")
            self.assertEqual(user_info.get("phone_number"), "")
            self.assertEqual(user_info.get("address"), "")
            self.assertEqual(user_info.get("wallet_balance_irr"), 0)

    def test_webapp_bootstrap_returns_profile_when_authenticated(self):
        """When authenticated via get_current_webapp_user, profile must be populated correctly."""
        app.dependency_overrides[get_current_webapp_user] = lambda: {
            "id": self.telegram_id,
            "first_name": "Ali",
        }
        with TestClient(app) as client:
            res = client.get(f"/api/webapp/bootstrap?telegram_id={self.telegram_id}")
            self.assertEqual(res.status_code, 200)
            data = res.json()
            user_info = data.get("user", {})
            self.assertEqual(user_info.get("full_name"), "علی علوی")
            self.assertEqual(user_info.get("phone_number"), "09121112233")
            self.assertEqual(user_info.get("wallet_balance_irr"), 5000000)

    def test_webapp_profile_update_requires_auth_and_prevents_tampering(self):
        """Updating profile must require Telegram authentication and match user id."""
        with TestClient(app) as client:
            # 1. Unauthenticated request must return 401
            res = client.post(
                "/api/webapp/profile",
                json={"telegram_id": self.telegram_id, "full_name": "Hacked Name"},
            )
            self.assertEqual(res.status_code, 401)

            # 2. Authenticated as attacker trying to edit victim's profile must return 403
            app.dependency_overrides[get_current_webapp_user] = lambda: {
                "id": 999999,
                "first_name": "Attacker",
            }
            res2 = client.post(
                "/api/webapp/profile",
                json={"telegram_id": self.telegram_id, "full_name": "Hacked Name"},
            )
            self.assertEqual(res2.status_code, 403)

    def test_webapp_orders_requires_authentication(self):
        """Getting orders history without authentication must return 401."""
        with TestClient(app) as client:
            res = client.get(f"/api/webapp/orders?telegram_id={self.telegram_id}")
            self.assertEqual(res.status_code, 401)

    def test_webapp_upload_receipt_requires_auth_and_checks_ownership(self):
        """Uploading receipt without auth returns 401; uploading for another user's order returns 403."""
        with TestClient(app) as client:
            jpg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 30

            # 1. Unauthenticated must return 401
            res1 = client.post(
                "/api/webapp/upload-receipt",
                data={"order_id": self.order_id},
                files={"receipt": ("receipt.jpg", BytesIO(jpg_bytes), "image/jpeg")},
            )
            self.assertEqual(res1.status_code, 401)

            # 2. Authenticated as different user must return 403
            app.dependency_overrides[get_current_webapp_user] = lambda: {
                "id": 888777,
                "first_name": "Other",
            }
            res2 = client.post(
                "/api/webapp/upload-receipt",
                data={"order_id": self.order_id},
                files={"receipt": ("receipt.jpg", BytesIO(jpg_bytes), "image/jpeg")},
            )
            self.assertEqual(res2.status_code, 403)

    def test_crypto_callback_xss_protection(self):
        """Crypto callback success page must escape order_id to prevent Reflected XSS."""
        with TestClient(app) as client:
            xss_payload = "<script>alert('XSS')</script>"
            res = client.get(f"/api/crypto/callback/success?order_id={xss_payload}")
            self.assertEqual(res.status_code, 200)
            self.assertNotIn("<script>alert('XSS')</script>", res.text)
            self.assertIn(html.escape(xss_payload), res.text)

    def test_woocommerce_webhook_disabled_rejection(self):
        """WooCommerce webhook must reject non-ping events when WooCommerce is disabled."""
        with TestClient(app) as client:
            with patch(
                "app.web.routes.woocommerce.get_wc_config", new_callable=AsyncMock
            ) as mock_cfg:
                mock_cfg.return_value = {"enabled": False}
                res = client.post(
                    "/api/woocommerce/webhook",
                    headers={"X-WC-Webhook-Topic": "product.updated"},
                    json={"id": 1, "name": "Fake Update"},
                )
                self.assertEqual(res.status_code, 403)
                self.assertIn("disabled", res.json().get("error", "").lower())
