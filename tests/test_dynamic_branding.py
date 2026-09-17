import unittest
import io
from fastapi.testclient import TestClient

from main import app
from app.config import settings, Settings
from app.database import init_db, get_session_context
from app.services.storefront_settings import (
    get_storefront_settings,
    get_storefront_setting,
    update_storefront_settings,
)


class TestDynamicBrandingAndMultiInstance(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()

    def test_settings_branding_and_port_aliases(self):
        """Verify Settings model resolves variable business fields and port aliases"""
        s = Settings(
            STORE_NAME="Apex Electronics",
            STORE_SLOGAN="Cutting edge gadgets",
            STORE_THEME_COLOR="#6366f1",
            STORE_CURRENCY="GBP",
            STORE_CURRENCY_SYMBOL="£",
            COMPOSE_PROJECT_NAME="apex_store",
            PORT="8088",
        )
        self.assertEqual(s.STORE_NAME, "Apex Electronics")
        self.assertEqual(s.STORE_SLOGAN, "Cutting edge gadgets")
        self.assertEqual(s.STORE_THEME_COLOR, "#6366f1")
        self.assertEqual(s.STORE_CURRENCY, "GBP")
        self.assertEqual(s.STORE_CURRENCY_SYMBOL, "£")
        self.assertEqual(s.COMPOSE_PROJECT_NAME, "apex_store")
        self.assertEqual(s.WEB_PORT, 8088)

    async def test_storefront_settings_service_keys(self):
        """Verify dynamic branding keys exist in storefront settings dictionary"""
        async with get_session_context() as session:
            cfg = await get_storefront_settings(session)
            self.assertIn("store_logo_url", cfg)
            self.assertIn("store_favicon_url", cfg)
            self.assertIn("brand_logo_icon", cfg)
            self.assertIn("store_theme_color", cfg)
            self.assertIn("currency", cfg)
            self.assertIn("currency_symbol", cfg)
            self.assertIn("bot_welcome_message", cfg)

            # Test helper
            val = await get_storefront_setting(session, "currency", "USD")
            self.assertIsInstance(val, str)

    def test_admin_update_branding_and_logo_upload(self):
        """Test updating brand identity, color theme, and uploading logo file in admin CMS"""
        with TestClient(app) as client:
            # 1. Login as admin
            auth_res = client.post(
                "/admin/login",
                data={
                    "username": settings.WEB_ADMIN_USERNAME,
                    "password": settings.WEB_ADMIN_PASSWORD,
                },
                follow_redirects=False,
            )
            self.assertIn(auth_res.status_code, (302, 307))
            cookies = {"store_admin_session": auth_res.cookies["store_admin_session"]}

            # 2. GET /admin/storefront contains new branding fields
            page = client.get("/admin/storefront", cookies=cookies)
            self.assertEqual(page.status_code, 200)
            self.assertIn("لوگو، فاوآیکون و رنگ سازمانی برند", page.text)
            self.assertIn("واحد پولی و نماد ارزی فروشگاه", page.text)
            self.assertIn("پیام خوش‌آمدگویی اختصاصی ربات تلگرام", page.text)

            # 3. POST new branding with a mock logo image file
            dummy_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4"
            files = {"logo_file": ("test_logo.png", io.BytesIO(dummy_png), "image/png")}
            data = {
                "store_name": "Nordic Apparel Studio",
                "store_slogan": "Minimalist Scandinavian Fashion",
                "store_theme_color": "#10b981",
                "currency": "EUR",
                "currency_symbol": "€",
                "brand_logo_icon": "👗",
                "bot_welcome_message": "Welcome to {store_name}, {first_name}! Enjoy your shopping.",
                "store_phone": "+46 8 123 4567",
                "store_address": "Kungsgatan 1, Stockholm, Sweden",
                "store_hours": "Mon-Fri 10-19",
                "telegram_channel": "@nordic_apparel",
                "telegram_support": "@nordic_support",
                "hero_title": "Autumn / Winter Collection 2026",
                "hero_subtitle": "Discover pure organic wool crafted in Sweden.",
                "announcement_enabled": "true",
                "announcement_text": "Free express shipping across Europe!",
            }

            post_res = client.post(
                "/admin/storefront",
                data=data,
                files=files,
                cookies=cookies,
                follow_redirects=False,
            )
            self.assertIn(post_res.status_code, (302, 303, 307))

            # 4. Check public storefront reflects updated branding & logo
            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertIn("Nordic Apparel Studio", home.text)
            self.assertIn("--primary: #10b981;", home.text)
            self.assertIn("/uploads/branding/logo_", home.text)
            self.assertIn("Autumn / Winter Collection 2026", home.text)

    async def test_bot_welcome_formatting(self):
        """Test formatting of dynamic welcome message with {store_name} and {first_name}"""
        async with get_session_context() as session:
            await update_storefront_settings(
                session,
                {
                    "store_name": "Nordic Apparel Studio",
                    "bot_welcome_message": "Hello {first_name}! Welcome to {store_name} on Telegram.",
                },
            )

            cfg = await get_storefront_settings(session)
            template = cfg.get("bot_welcome_message")
            rendered = template.replace("{first_name}", "Alice").replace(
                "{store_name}", cfg.get("store_name")
            )
            self.assertEqual(
                rendered, "Hello Alice! Welcome to Nordic Apparel Studio on Telegram."
            )
