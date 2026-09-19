import unittest
from fastapi.testclient import TestClient

from main import app
from app.database import init_db


class TestStorefrontImprovements(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()
        self.client = TestClient(app)

    async def test_order_tracking_routes(self):
        # Test /order-track
        res1 = self.client.get("/order-track")
        self.assertEqual(res1.status_code, 200)
        self.assertIn("پیگیری آنلاین وضعیت سفارش", res1.text)

        # Test /order-tracking
        res2 = self.client.get("/order-tracking")
        self.assertEqual(res2.status_code, 200)
        self.assertIn("پیگیری آنلاین وضعیت سفارش", res2.text)

    async def test_store_login_page(self):
        res = self.client.get("/auth/login")
        self.assertEqual(res.status_code, 200)
        self.assertIn("ورود سریع و امن با تلگرام", res.text)
        self.assertIn("telegram-login.js", res.text)

    async def test_header_icon_only_buttons_and_toast(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        # Check toast is styled and hidden
        self.assertIn('id="store-toast"', res.text)
        self.assertIn(".store-toast", res.text)
        # Check header buttons
        self.assertIn('href="/wishlist"', res.text)
        self.assertIn("header-wishlist-badge", res.text)
        self.assertIn("header-cart-badge", res.text)
        self.assertIn('href="/my-account"', res.text)

    async def test_hero_section_no_tracking_button_and_has_image_slot(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        # Verify no tracking button in hero CTA
        self.assertNotIn("پیگیری آنلاین سفارش", res.text)
        # Verify hero image container is present
        self.assertTrue(
            ("sf.hero_image_url" in res.text)
            or ("قاب تصویر بنر هیرو" in res.text)
            or ("تصویر بنر هیرو" in res.text)
            or ("aspect-[4/3]" in res.text)
        )
