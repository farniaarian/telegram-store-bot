import unittest
import httpx
import hmac
import hashlib
import base64
import json
from unittest.mock import patch
from fastapi.testclient import TestClient
from sqlalchemy.future import select
from sqlalchemy import delete

from main import app
from app.config import settings
from app.database import get_session_context, init_db
from app.models.product import Product, Category
from app.services.woocommerce import (
    get_wc_config,
    test_wc_connection as wc_test_connection,
    sync_products_from_wc,
    handle_wc_webhook,
    push_product_to_wc,
    download_wc_image,
    extract_brand_from_wc_data,
)


class TestWooCommerceIntegration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()

    async def test_wc_config_defaults(self):
        """Test WooCommerce configuration retrieval with defaults"""
        async with get_session_context() as session:
            conf = await get_wc_config(session)
            self.assertIn("enabled", conf)
            self.assertIn("url", conf)
            self.assertIn("consumer_key", conf)
            self.assertIn("sync_prices_to_wc", conf)

    async def test_wc_test_connection_mock(self):
        """Test test_wc_connection with mock server response"""

        def handler(request: httpx.Request):
            if "/system_status" in str(request.url):
                return httpx.Response(
                    200,
                    json={
                        "environment": {
                            "site_title": "My WordPress Store",
                            "home_url": "https://mystore.example.com",
                            "version": "8.5.0",
                            "wp_version": "6.4.2",
                        }
                    },
                )
            return httpx.Response(404)

        mock_transport = httpx.MockTransport(handler)

        with patch("app.services.woocommerce.get_wc_client") as mock_client:
            mock_client.return_value = httpx.AsyncClient(
                base_url="https://mystore.example.com/wp-json/wc/v3",
                transport=mock_transport,
            )

            success, message, info = await wc_test_connection(
                url="https://mystore.example.com", key="ck_test123", secret="cs_test123"
            )
            self.assertTrue(success)
            self.assertIn("8.5.0", message)
            self.assertEqual(info.get("site_title"), "My WordPress Store")

    async def test_wc_product_sync_mock(self):
        """Test syncing categories and products from WooCommerce"""

        def handler(request: httpx.Request):
            url_str = str(request.url)
            if "/products/categories" in url_str:
                return httpx.Response(
                    200,
                    json=[
                        {"id": 101, "name": "دسته‌بندی ووکامرس", "description": "تست"}
                    ],
                )
            elif "/products" in url_str:
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": 2001,
                            "name": "محصول تست ووکامرس",
                            "sku": "WC-SKU-01",
                            "regular_price": "25.0",  # USD price
                            "manage_stock": True,
                            "stock_quantity": 14,
                            "stock_status": "instock",
                            "categories": [{"id": 101}],
                            "meta_data": [{"key": "_usd_price", "value": "25.0"}],
                        }
                    ],
                )
            return httpx.Response(404)

        mock_transport = httpx.MockTransport(handler)

        with patch("app.services.woocommerce.get_wc_client") as mock_client:
            mock_client.return_value = httpx.AsyncClient(
                base_url="https://mystore.example.com/wp-json/wc/v3",
                transport=mock_transport,
            )

            async with get_session_context() as session:
                with patch("app.services.woocommerce.get_wc_config") as mock_conf:
                    mock_conf.return_value = {
                        "enabled": True,
                        "url": "https://mystore.example.com",
                        "consumer_key": "ck_test",
                        "consumer_secret": "cs_test",
                        "sync_prices_to_wc": False,
                        "usd_meta_key": "_usd_price",
                    }

                    result = await sync_products_from_wc(session)
                    self.assertTrue(result["success"])
                    self.assertGreaterEqual(result["created"] + result["updated"], 1)

                    # Verify product was inserted into local DB
                    prod_res = await session.execute(
                        select(Product).where(Product.wc_product_id == 2001)
                    )
                    prod = prod_res.scalar_one_or_none()
                    self.assertIsNotNone(prod)
                    self.assertEqual(prod.title, "محصول تست ووکامرس")
                    self.assertEqual(prod.stock_quantity, 14)
                    self.assertGreater(prod.current_price_irr, 0)

    async def test_wc_webhook_product_updated(self):
        """Test real-time webhook updating local product stock and price"""
        async with get_session_context() as session:
            # Clean up product with id 3001 if exists
            existing = await session.execute(
                select(Product).where(Product.wc_product_id == 3001)
            )
            old_p = existing.scalar_one_or_none()
            if old_p:
                await session.delete(old_p)
                await session.commit()

            # Create a test product with wc_product_id
            p = Product(
                wc_product_id=3001,
                title="کالای قبل از وب‌هوک",
                base_price_usd=10.0,
                current_price_irr=1000000,
                stock_quantity=5,
            )
            session.add(p)
            await session.commit()

            # Simulate incoming webhook payload from WooCommerce
            webhook_payload = {
                "id": 3001,
                "name": "کالای آپدیت‌شده توسط وب‌هوک",
                "stock_quantity": 22,
                "stock_status": "instock",
                "regular_price": "30.0",
                "meta_data": [{"key": "_usd_price", "value": "30.0"}],
            }

            res = await handle_wc_webhook("product.updated", webhook_payload, session)
            self.assertEqual(res.get("status"), "synced")

            # Check DB updated
            refreshed = await session.execute(
                select(Product).where(Product.wc_product_id == 3001)
            )
            updated_p = refreshed.scalar_one_or_none()
            self.assertEqual(updated_p.title, "کالای آپدیت‌شده توسط وب‌هوک")
            self.assertEqual(updated_p.stock_quantity, 22)

    def test_wc_admin_and_webhook_endpoints(self):
        """Test web admin WooCommerce settings page and webhook HTTP endpoint"""
        with TestClient(app) as client:
            # 1. Login
            auth_res = client.post(
                "/admin/login",
                data={
                    "username": settings.WEB_ADMIN_USERNAME,
                    "password": settings.WEB_ADMIN_PASSWORD,
                },
                follow_redirects=False,
            )
            self.assertEqual(auth_res.status_code, 302)
            cookie_val = auth_res.cookies["store_admin_session"]

            # 2. Get WooCommerce admin page
            wc_page = client.get(
                "/admin/woocommerce", cookies={"store_admin_session": cookie_val}
            )
            self.assertEqual(wc_page.status_code, 200)
            self.assertIn("ووکامرس", wc_page.text)
            self.assertIn("Consumer Key", wc_page.text)

            # 3. Post WooCommerce settings
            test_secret = "test_webhook_secret_value_123"
            save_res = client.post(
                "/admin/woocommerce/settings",
                data={
                    "wc_enabled": "true",
                    "wc_url": "https://mystore.example.com",
                    "wc_consumer_key": "ck_new_123",
                    "wc_consumer_secret": "cs_new_123",
                    "wc_webhook_secret": test_secret,
                    "wc_sync_prices_to_wc": "true",
                    "wc_usd_meta_key": "_usd_price",
                },
                cookies={"store_admin_session": cookie_val},
                follow_redirects=False,
            )
            self.assertEqual(save_res.status_code, 302)

            # 4. Public Webhook endpoint
            payload_data = {"id": 9999, "name": "کالای وب‌هوک تستی", "stock_quantity": 3}
            raw_body = json.dumps(payload_data).encode("utf-8")
            valid_sig = base64.b64encode(
                hmac.new(test_secret.encode("utf-8"), raw_body, hashlib.sha256).digest()
            ).decode("utf-8")

            wh_res = client.post(
                "/api/woocommerce/webhook",
                headers={
                    "X-WC-Webhook-Topic": "product.updated",
                    "X-WC-Webhook-Signature": valid_sig,
                    "Content-Type": "application/json",
                },
                content=raw_body,
            )
            self.assertEqual(wh_res.status_code, 200)
            self.assertTrue(wh_res.json().get("received"))

            # 5. WooCommerce Ping test (action.woocommerce_webhook_should_deliver) with url-encoded body
            ping_res = client.post(
                "/api/woocommerce/webhook",
                headers={
                    "X-WC-Webhook-Topic": "action.woocommerce_webhook_should_deliver",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                content=b"webhook_id=123",
            )
            self.assertEqual(ping_res.status_code, 200)
            self.assertTrue(ping_res.json().get("received"))

    async def test_bi_directional_push_product(self):
        """Test bi-directional: pushing newly created bot product to WooCommerce"""

        def handler(request: httpx.Request):
            if "/products" in str(request.url) and request.method == "POST":
                return httpx.Response(
                    201, json={"id": 5555, "name": "کالای ثبت شده در ربات"}
                )
            return httpx.Response(404)

        mock_transport = httpx.MockTransport(handler)

        with patch("app.services.woocommerce.get_wc_client") as mock_client:
            mock_client.return_value = httpx.AsyncClient(
                base_url="https://mystore.example.com/wp-json/wc/v3",
                transport=mock_transport,
            )

            async with get_session_context() as session:
                await session.execute(
                    delete(Product).where(Product.wc_product_id == 5555)
                )
                await session.commit()
                with patch("app.services.woocommerce.get_wc_config") as mock_conf:
                    mock_conf.return_value = {
                        "enabled": True,
                        "url": "https://mystore.example.com",
                        "consumer_key": "ck_test",
                        "consumer_secret": "cs_test",
                        "usd_meta_key": "_usd_price",
                    }

                    p = Product(
                        title="کالای ثبت شده در ربات",
                        base_price_usd=12.5,
                        current_price_irr=1200000,
                        stock_quantity=8,
                    )
                    session.add(p)
                    await session.commit()

                    wc_id = await push_product_to_wc(session, p)
                    self.assertEqual(wc_id, 5555)
                    self.assertEqual(p.wc_product_id, 5555)

    async def test_wc_image_download_and_brand_extraction(self):
        """Test brand extraction from WooCommerce data and image downloading"""
        # 1. Brand extraction from attributes
        wc_data_attr = {
            "attributes": [
                {"name": "برند", "options": ["Royal Canin"]},
                {"name": "رنگ", "options": ["قرمز"]},
            ]
        }
        self.assertEqual(extract_brand_from_wc_data(wc_data_attr), "Royal Canin")

        # 2. Brand extraction from brands field
        wc_data_field = {"brands": [{"name": "Samsung"}]}
        self.assertEqual(extract_brand_from_wc_data(wc_data_field), "Samsung")

        # 3. Brand extraction from meta_data
        wc_data_meta = {"meta_data": [{"key": "brand", "value": "Apple"}]}
        self.assertEqual(extract_brand_from_wc_data(wc_data_meta), "Apple")

        # 4. Image download mock
        from unittest.mock import AsyncMock, MagicMock

        with patch("httpx.AsyncClient") as mock_client:
            mock_client_inst = AsyncMock()
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.content = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00FakeImageData"
            mock_client_inst.get.return_value = mock_resp
            mock_client.return_value.__aenter__.return_value = mock_client_inst

            local_url = await download_wc_image(
                "https://example.com/wp-content/uploads/my-product.jpg", "product-1234"
            )
            self.assertIsNotNone(local_url)
            self.assertTrue(local_url.startswith("/uploads/products/"))
            self.assertIn("wc_product-1234", local_url)

    async def test_wc_webhook_category_and_brand_sync(self):
        """Test webhook handling for category.created and product.created with category/brand"""
        async with get_session_context() as session:
            # 1. Category created webhook
            cat_payload = {
                "id": 777,
                "name": "پت شاپ آنلاین",
                "description": "دسته‌بندی لوازم حیوانات خانگی",
            }
            res_cat = await handle_wc_webhook("category.created", cat_payload, session)
            self.assertEqual(res_cat.get("status"), "category_synced")

            cat_q = await session.execute(
                select(Category).where(Category.name == "پت شاپ آنلاین")
            )
            cat = cat_q.scalar_one_or_none()
            self.assertIsNotNone(cat)
            self.assertEqual(cat.description, "دسته‌بندی لوازم حیوانات خانگی")

            # 2. Product created webhook with category and brand
            prod_payload = {
                "id": 8888,
                "name": "کالای کامل ووکامرس",
                "regular_price": "50.0",
                "stock_quantity": 30,
                "stock_status": "instock",
                "categories": [{"id": 777, "name": "پت شاپ آنلاین"}],
                "attributes": [{"name": "brand", "options": ["Happy Dog"]}],
                "meta_data": [{"key": "_usd_price", "value": "50.0"}],
            }
            res_prod = await handle_wc_webhook("product.created", prod_payload, session)
            self.assertEqual(res_prod.get("status"), "synced")

            prod_q = await session.execute(
                select(Product).where(Product.wc_product_id == 8888)
            )
            prod = prod_q.scalar_one_or_none()
            self.assertIsNotNone(prod)
            self.assertEqual(prod.title, "کالای کامل ووکامرس")
            self.assertEqual(prod.category_id, cat.id)
            self.assertEqual(prod.brand, "Happy Dog")
            self.assertEqual(prod.stock_quantity, 30)

            # 3. Product updated webhook - changing brand and stock
            update_payload = {
                "id": 8888,
                "name": "کالای کامل ووکامرس ویرایش‌شده",
                "regular_price": "60.0",
                "stock_quantity": 25,
                "stock_status": "instock",
                "categories": [{"id": 777, "name": "پت شاپ آنلاین"}],
                "attributes": [{"name": "brand", "options": ["Josera"]}],
            }
            res_update = await handle_wc_webhook(
                "product.updated", update_payload, session
            )
            self.assertEqual(res_update.get("status"), "synced")

            await session.refresh(prod)
            self.assertEqual(prod.title, "کالای کامل ووکامرس ویرایش‌شده")
            self.assertEqual(prod.brand, "Josera")
            self.assertEqual(prod.stock_quantity, 25)


if __name__ == "__main__":
    unittest.main()
