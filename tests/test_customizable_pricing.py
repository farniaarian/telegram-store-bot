import os
import unittest
from unittest.mock import patch, AsyncMock
from sqlalchemy import delete
from sqlalchemy.future import select

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///./data/test_pricing.db"
os.environ["BOT_TOKEN"] = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz1234567"

from app.database import init_db, get_session_context, engine
from app.models.product import Product, Category
from app.models.setting import AppSetting
from app.services.currency import (
    AED_PEG_RATE,
    fetch_live_aed_rate,
    fetch_live_rate_by_currency,
    get_extended_pricing_config,
    update_all_product_prices,
    convert_product_price,
    format_currency_amount,
    set_setting_value,
)
from app.services.scheduler import job_daily_currency_update


class TestCustomizablePricing(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()
        async with get_session_context() as session:
            for model in [Product, Category, AppSetting]:
                try:
                    await session.execute(delete(model))
                except Exception:
                    pass
            await session.commit()

    async def asyncTearDown(self):
        async with engine.begin() as conn:
            await conn.run_sync(Product.metadata.drop_all)

    async def test_aed_peg_conversion(self):
        """Test AED rate is properly calculated based on USD pegged rate (1 USD = 3.6725 AED)"""
        # Given USD rate = 95,000 Toman
        expected_aed = round(95000 / AED_PEG_RATE, 1)  # 25867.9
        aed_rate = await fetch_live_aed_rate(usd_rate=95000.0)
        self.assertAlmostEqual(aed_rate, expected_aed, places=1)

        # Test fetch_live_rate_by_currency
        with patch(
            "app.services.currency.fetch_live_usd_rate", AsyncMock(return_value=95000.0)
        ):
            rate_usd = await fetch_live_rate_by_currency("USD")
            self.assertEqual(rate_usd, 95000.0)

            rate_aed = await fetch_live_rate_by_currency("AED")
            self.assertAlmostEqual(rate_aed, expected_aed, places=1)

    async def test_base_currency_selection(self):
        """Test products are priced using USD rate when base is USD, and AED rate when base is AED"""
        async with get_session_context() as session:
            # Create a test product with base_price_usd = 10.0
            prod = Product(
                title="غذای سگ وارداتی", base_price_usd=10.0, current_price_irr=0
            )
            session.add(prod)
            await session.commit()

            # 1. Base Currency = USD (Rate: 90,000, Margin: 0, Fee: 0)
            await set_setting_value(session, "pricing_base_currency", "USD")
            await set_setting_value(session, "usd_rate", "90000")
            await set_setting_value(session, "aed_rate", "25000")
            await set_setting_value(session, "margin_percent", "0")
            await set_setting_value(session, "fixed_fee", "0")
            await set_setting_value(session, "margin_mode", "MARKUP")

            count = await update_all_product_prices(
                session, target_currency="USD", force=True
            )
            self.assertGreater(count, 0)

            # Reload product
            res = await session.execute(
                select(Product).where(Product.title == "غذای سگ وارداتی")
            )
            prod_db = res.scalar_one()
            # 10.0 * 90,000 = 900,000 Toman
            self.assertEqual(prod_db.current_price_irr, 900000)

            # 2. Base Currency = AED (Rate: 25,000, Margin: 0, Fee: 0)
            await set_setting_value(session, "pricing_base_currency", "AED")
            count_aed = await update_all_product_prices(
                session, target_currency="AED", force=True
            )
            self.assertGreater(count_aed, 0)

            res_aed = await session.execute(
                select(Product).where(Product.title == "غذای سگ وارداتی")
            )
            prod_db_aed = res_aed.scalar_one()
            # 10.0 * 25,000 = 250,000 Toman
            self.assertEqual(prod_db_aed.current_price_irr, 250000)

    async def test_rate_change_threshold(self):
        """Test that rate updates below threshold are skipped, while updates >= threshold are applied"""
        async with get_session_context() as session:
            prod = Product(
                title="کالای تستی آستانه", base_price_usd=10.0, current_price_irr=100000
            )
            session.add(prod)
            await session.commit()

            # Set initial state: USD rate = 95,000, Threshold = 500 Toman
            await set_setting_value(session, "pricing_base_currency", "USD")
            await set_setting_value(session, "usd_rate", "95000")
            await set_setting_value(session, "last_repriced_usd_rate", "95000")
            await set_setting_value(session, "rate_change_threshold", "500")
            await set_setting_value(session, "margin_percent", "0")
            await set_setting_value(session, "fixed_fee", "0")

            # Try updating with delta = 100 Toman (95,100) -> Below 500 threshold
            updated_count = await update_all_product_prices(
                session, new_rate=95100.0, force=False
            )
            self.assertEqual(updated_count, 0)

            # Verify rate was NOT updated in DB
            conf = await get_extended_pricing_config(session)
            self.assertEqual(conf["usd_rate"], 95000.0)

            # Now try updating with delta = 600 Toman (95,600) -> Greater than 500 threshold
            updated_count_2 = await update_all_product_prices(
                session, new_rate=95600.0, force=False
            )
            self.assertEqual(updated_count_2, 1)

            # Verify rate was updated and product repriced: 10.0 * 95,600 = 956,000
            res = await session.execute(
                select(Product).where(Product.title == "کالای تستی آستانه")
            )
            prod_updated = res.scalar_one()
            self.assertEqual(prod_updated.current_price_irr, 956000)

            # Test force=True bypasses threshold: rate is updated in DB even if delta is below threshold
            updated_force = await update_all_product_prices(
                session, new_rate=95650.0, force=True
            )
            conf_force = await get_extended_pricing_config(session)
            self.assertEqual(conf_force["usd_rate"], 95650.0)

            # Test force with a price change: 97,000 Toman -> product repriced to 970,000
            updated_force_2 = await update_all_product_prices(
                session, new_rate=97000.0, force=True
            )
            self.assertEqual(updated_force_2, 1)

    async def test_scheduler_auto_update_toggle(self):
        """Test scheduler job respects auto_update_prices toggle"""
        mock_bot = AsyncMock()

        async with get_session_context() as session:
            prod = Product(
                title="کالای اسکلور", base_price_usd=10.0, current_price_irr=500000
            )
            session.add(prod)
            await session.commit()

            # 1. When auto_update_prices is False
            await set_setting_value(session, "auto_update_prices", "false")
            await set_setting_value(session, "usd_rate", "50000")

        with patch(
            "app.services.scheduler.fetch_live_rate_by_currency",
            AsyncMock(return_value=90000.0),
        ):
            await job_daily_currency_update(mock_bot)

        # Product price should NOT have changed
        async with get_session_context() as session:
            res = await session.execute(
                select(Product).where(Product.title == "کالای اسکلور")
            )
            prod_after = res.scalar_one()
            self.assertEqual(prod_after.current_price_irr, 500000)

            # 2. When auto_update_prices is True
            await set_setting_value(session, "auto_update_prices", "true")
            await set_setting_value(session, "rate_change_threshold", "0")
            await set_setting_value(session, "margin_percent", "0")
            await set_setting_value(session, "fixed_fee", "0")

        with patch(
            "app.services.scheduler.fetch_live_rate_by_currency",
            AsyncMock(return_value=90000.0),
        ):
            await job_daily_currency_update(mock_bot)

        # Product price should now be updated: 10.0 * 90,000 = 900,000
        async with get_session_context() as session:
            res2 = await session.execute(
                select(Product).where(Product.title == "کالای اسکلور")
            )
            prod_after2 = res2.scalar_one()
            self.assertEqual(prod_after2.current_price_irr, 900000)

    async def test_convert_product_price_aed(self):
        """Test convert_product_price and format_currency_amount support AED"""
        prod = Product(current_price_irr=260000)
        raw, formatted = convert_product_price(
            prod, currency="AED", usd_rate=95000, eur_rate=102000, aed_rate=26000
        )
        self.assertEqual(raw, 10.0)
        self.assertEqual(formatted, "10.00 AED")

        fmt = format_currency_amount(15.5, "AED")
        self.assertEqual(fmt, "15.50 AED")

    def test_admin_settings_web_flow(self):
        """Test web admin settings: GET /admin/settings, POST /admin/settings/pricing and POST /admin/api/update-rates"""
        from fastapi.testclient import TestClient
        from main import app
        from app.config import settings

        with TestClient(app) as client:
            # Login
            login_res = client.post(
                "/admin/login",
                data={
                    "username": settings.WEB_ADMIN_USERNAME,
                    "password": settings.WEB_ADMIN_PASSWORD,
                },
                follow_redirects=False,
            )
            cookie = login_res.cookies["store_admin_session"]

            # 1. GET /admin/settings
            res = client.get("/admin/settings", cookies={"store_admin_session": cookie})
            self.assertEqual(res.status_code, 200)
            self.assertIn("ارز پایه محاسبات قیمت کالاها", res.text)
            self.assertIn("بروزرسانی خودکار روزانه قیمت‌ها", res.text)
            self.assertIn("درهم امارات (AED)", res.text)
            self.assertIn("آستانه نوسان نرخ برای آپدیت", res.text)

            # 2. POST /admin/settings/pricing
            post_res = client.post(
                "/admin/settings/pricing",
                cookies={"store_admin_session": cookie},
                data={
                    "usd_rate": "96000",
                    "aed_rate": "26140",
                    "pricing_base_currency": "AED",
                    "auto_update_enabled": "true",
                    "rate_change_threshold": "100",
                    "margin_percent": "12.5",
                    "fixed_fee": "25000",
                    "daily_hour": "10",
                    "margin_mode": "MARKUP",
                    "margin_scope": "PER_PRODUCT",
                },
                follow_redirects=False,
            )
            self.assertEqual(post_res.status_code, 302)

            # 3. POST /admin/api/update-rates
            api_res = client.post(
                "/admin/api/update-rates", cookies={"store_admin_session": cookie}
            )
            self.assertEqual(api_res.status_code, 200)
            json_data = api_res.json()
            self.assertTrue(json_data["success"])
            self.assertEqual(json_data["currency"], "AED")
            self.assertIn("rate", json_data)
            self.assertIn("updated_count", json_data)
