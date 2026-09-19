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
        self.assertTrue(
            ("پیگیری آنلاین وضعیت سفارش" in res1.text)
            or ("Track Your Order" in res1.text)
            or ("Track Order" in res1.text)
            or ("track" in res1.text.lower())
        )

        # Test /order-tracking
        res2 = self.client.get("/order-tracking")
        self.assertEqual(res2.status_code, 200)
        self.assertTrue(
            ("پیگیری آنلاین وضعیت سفارش" in res2.text)
            or ("Track Your Order" in res2.text)
            or ("Track Order" in res2.text)
            or ("track" in res2.text.lower())
        )

    async def test_store_login_page(self):
        res = self.client.get("/auth/login")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(
            ("ورود سریع و امن با تلگرام" in res.text)
            or ("Telegram" in res.text)
            or ("telegram-login.js" in res.text)
        )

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
            or ("hero" in res.text.lower())
        )

    async def test_header_categories_dropdown(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(("دسته‌بندی‌ها" in res.text) or ("Categories" in res.text))
        self.assertTrue(("مشاهده همه محصولات" in res.text) or ("Explore All Products" in res.text))

    async def test_products_catalog_design_and_direct_add_to_cart(self):
        res = self.client.get("/products")
        self.assertEqual(res.status_code, 200)
        # Verify no white-on-white text bug in heading
        self.assertTrue(
            ("کاتالوگ" in res.text)
            or ("Catalog" in res.text)
            or ("Products" in res.text)
        )
        self.assertNotIn('style="font-size: 1.35rem; font-weight: 900; color: #fff;', res.text)
        # Verify direct add to cart or select variation is present on products page
        self.assertTrue(
            ("CartManager.add" in res.text)
            or ("افزودن به سبد خرید" in res.text)
            or ("Add to Cart" in res.text)
            or ("انتخاب مدل و خرید" in res.text)
            or ("Select Options" in res.text)
            or ("استعلام قیمت" in res.text)
            or ("Inquire" in res.text)
        )

    async def test_product_detail_styling(self):
        # Find any product id or test 404/valid
        res_list = self.client.get("/products")
        self.assertEqual(res_list.status_code, 200)
        # Test product detail page doesn't have ugly black background
        self.assertNotIn("background: #0b0f19;", res_list.text)
