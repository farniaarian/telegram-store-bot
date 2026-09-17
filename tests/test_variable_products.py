import os
import unittest
import httpx
from unittest.mock import patch
from sqlalchemy.future import select

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///./data/test_store.db"
os.environ["BOT_TOKEN"] = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz1234567"

from app.database import init_db, get_session_context, engine, Base
from app.models.product import Product, ProductVariation
from app.models.order import Order, OrderItem, OrderStatus
from app.models.user import User
from app.services.inventory import deduct_order_inventory, check_cart_stock
from app.services.woocommerce import push_product_to_wc


class TestVariableProductsSystem(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()

    async def asyncTearDown(self):
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)

    async def test_variable_product_model_and_properties(self):
        """Test creating a variable product with child variations and checking aggregated properties"""
        async with get_session_context() as session:
            prod = Product(
                title="غذای سگ رفلکس پلاس", product_type="variable", stock_quantity=0
            )
            session.add(prod)
            await session.flush()

            var1 = ProductVariation(
                product_id=prod.id,
                title="۱.۵ کیلوگرم",
                base_price_usd=12.0,
                current_price_irr=1200000,
                stock_quantity=10,
                is_active=True,
            )
            var2 = ProductVariation(
                product_id=prod.id,
                title="۱۵ کیلوگرم",
                base_price_usd=70.0,
                current_price_irr=7000000,
                stock_quantity=3,
                is_active=True,
            )
            session.add_all([var1, var2])
            await session.commit()

            # Refresh product
            res = await session.execute(select(Product).where(Product.id == prod.id))
            saved_prod = res.scalar_one()

            self.assertTrue(saved_prod.is_variable)
            self.assertEqual(len(saved_prod.variations), 2)
            self.assertEqual(saved_prod.min_price_irr, 1200000)
            self.assertEqual(saved_prod.max_price_irr, 7000000)
            self.assertEqual(saved_prod.total_stock, 13)
            self.assertTrue(saved_prod.is_in_stock)

    async def test_cart_stock_check_with_variations(self):
        """Test check_cart_stock for variations"""
        async with get_session_context() as session:
            prod = Product(title="غذای گربه", product_type="variable")
            session.add(prod)
            await session.flush()

            var = ProductVariation(
                product_id=prod.id,
                title="طعم سالمون - ۲ کیلو",
                current_price_irr=950000,
                stock_quantity=4,
                is_active=True,
            )
            session.add(var)
            await session.commit()

            # 1. Requesting 3 should succeed
            valid, msg = await check_cart_stock(session, [(prod.id, 3, var.id)])
            self.assertTrue(valid)

            # 2. Requesting 5 should fail
            valid, msg = await check_cart_stock(session, [(prod.id, 5, var.id)])
            self.assertFalse(valid)
            self.assertIn("موجودی", msg)

    async def test_inventory_deduction_for_variations(self):
        """Test inventory deduction when an order with variation items is approved"""
        async with get_session_context() as session:
            prod = Product(title="غذای خشک", product_type="variable", stock_quantity=20)
            session.add(prod)
            await session.flush()

            var = ProductVariation(
                product_id=prod.id,
                title="۳ کیلوگرم",
                current_price_irr=1500000,
                stock_quantity=10,
                is_active=True,
            )
            session.add(var)
            await session.flush()

            user = User(telegram_id=987654321, full_name="کاربر تست متغیر")
            session.add(user)
            await session.flush()

            order = Order(
                order_number="ORD-TEST-VAR",
                user_id=user.id,
                total_amount_irr=3000000,
                status=OrderStatus.PENDING_APPROVAL.value,
            )
            session.add(order)
            await session.flush()

            item = OrderItem(
                order_id=order.id,
                product_id=prod.id,
                variation_id=var.id,
                variation_title=var.title,
                product_title=prod.title,
                quantity=2,
                unit_price_irr=1500000,
                total_price_irr=3000000,
            )
            session.add(item)
            await session.commit()

            # Deduct inventory
            await deduct_order_inventory(session, order.id)

            # Check remaining variation stock
            await session.refresh(var)
            await session.refresh(prod)
            self.assertEqual(var.stock_quantity, 8)
            self.assertEqual(prod.stock_quantity, 18)

    async def test_push_variable_product_to_wc(self):
        """Test bi-directional push of a variable product and child variations to WooCommerce"""

        def handler(request: httpx.Request):
            url_str = str(request.url)
            if (
                request.method == "POST"
                and "/products" in url_str
                and "variations" not in url_str
            ):
                return httpx.Response(201, json={"id": 8888, "name": "غذای سگ رفلکس"})
            elif request.method == "POST" and "/variations/batch" in url_str:
                return httpx.Response(
                    200,
                    json={
                        "create": [
                            {
                                "id": 9901,
                                "attributes": [
                                    {"name": "مشخصات", "option": "۱.۵ کیلو"}
                                ],
                            },
                            {
                                "id": 9902,
                                "attributes": [{"name": "مشخصات", "option": "۱۵ کیلو"}],
                            },
                        ]
                    },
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
                        "usd_meta_key": "_usd_price",
                    }

                    prod = Product(title="غذای سگ رفلکس", product_type="variable")
                    session.add(prod)
                    await session.flush()

                    v1 = ProductVariation(
                        product_id=prod.id,
                        title="۱.۵ کیلو",
                        base_price_usd=12.0,
                        current_price_irr=1200000,
                        stock_quantity=5,
                    )
                    v2 = ProductVariation(
                        product_id=prod.id,
                        title="۱۵ کیلو",
                        base_price_usd=65.0,
                        current_price_irr=6500000,
                        stock_quantity=2,
                    )
                    session.add_all([v1, v2])
                    await session.commit()

                    wc_id = await push_product_to_wc(session, prod)
                    self.assertEqual(wc_id, 8888)
                    self.assertEqual(prod.wc_product_id, 8888)
                    self.assertEqual(v1.wc_variation_id, 9901)
                    self.assertEqual(v2.wc_variation_id, 9902)

    async def test_webapp_bootstrap_with_null_variations_and_brands(self):
        """Test webapp_bootstrap handles None variation values and returns brands/tags safely"""
        from app.web.routes.webapp import webapp_bootstrap
        import json

        async with get_session_context() as session:
            # Create a variable product with None current_price_irr and None stock_quantity
            prod = Product(
                title="کالای متغیر تستی مدل پرو",
                brand="برند نمونه تست",
                product_type="variable",
                stock_quantity=0,
                is_active=True,
            )
            session.add(prod)
            await session.flush()

            var_null = ProductVariation(
                product_id=prod.id,
                title="۴۰۰ گرم",
                base_price_usd=None,
                current_price_irr=None,
                stock_quantity=None,
                is_active=True,
            )
            session.add(var_null)
            await session.commit()

            # Execute webapp_bootstrap
            resp = await webapp_bootstrap(telegram_id="99999", db=session)
            self.assertEqual(resp.status_code, 200)

            data = json.loads(resp.body.decode("utf-8"))
            self.assertIn("categories", data)
            self.assertIn("products", data)
            self.assertIn("brands", data)
            self.assertIn("tags", data)
            self.assertIn("برند نمونه تست", data["brands"])
            self.assertTrue(len(data["brands"]) > 0)
            self.assertTrue(len(data["tags"]) > 0)

            # Check that the product was parsed without 500
            p_dict = next(p for p in data["products"] if p["id"] == prod.id)
            self.assertEqual(p_dict["min_price_irr"], 0)
            self.assertEqual(p_dict["max_price_irr"], 0)
            self.assertEqual(p_dict["total_stock"], 0)
            self.assertEqual(p_dict["brand"], "برند نمونه تست")

    async def test_webapp_create_order_checkout(self):
        """Test webapp_create_order successfully handles order submission without CustomerType AttributeError"""
        from app.web.routes.webapp import (
            webapp_create_order,
            WebAppOrderCreateRequest,
            WebAppCartItem,
        )
        import json

        async with get_session_context() as session:
            prod = Product(
                title="کالای نمونه تستی مدل استاندارد",
                current_price_irr=19020000,
                stock_quantity=10,
                is_active=True,
            )
            session.add(prod)
            await session.commit()

            req = WebAppOrderCreateRequest(
                telegram_id=987654321,
                username="arianf",
                customer_name="Arian.F",
                phone="09373305751",
                address="تهران، خیابان نیلوفر پلاک ۱۲",
                postal_code="1234567890",
                currency="IRT",
                items=[WebAppCartItem(product_id=prod.id, quantity=1)],
            )

            resp = await webapp_create_order(payload=req, db=session)
            self.assertEqual(resp.status_code, 200)

            data = json.loads(resp.body.decode("utf-8"))
            self.assertTrue(data.get("success"))
            self.assertIn("order_id", data)
            self.assertIn("bank_card", data)
            self.assertIn("card_number", data["bank_card"])

            # Verify order in DB
            order_res = await session.execute(
                select(Order).where(Order.id == data["order_id"])
            )
            order = order_res.scalar_one_or_none()
            self.assertIsNotNone(order)
            self.assertEqual(order.total_amount_irr, 19020000)

            # Verify user in DB
            user_res = await session.execute(
                select(User).where(User.id == order.user_id)
            )
            user_obj = user_res.scalar_one_or_none()
            self.assertIsNotNone(user_obj)
            self.assertEqual(user_obj.telegram_id, 987654321)
            self.assertEqual(user_obj.full_name, "Arian.F")

    async def test_webapp_profile_update_and_bootstrap(self):
        """Test webapp_update_profile saves user details and webapp_bootstrap returns full profile"""
        from app.web.routes.webapp import (
            webapp_update_profile,
            WebAppProfileUpdateRequest,
            webapp_bootstrap,
        )
        import json

        async with get_session_context() as session:
            # Update/create profile
            req = WebAppProfileUpdateRequest(
                telegram_id=777888999,
                full_name="سارا احمدی",
                phone_number="09191234567",
                address="تهران، ولنجک، کوچه بیستم، پلاک ۵",
                postal_code="1985712345",
                preferred_currency="USD",
                username="sara_a",
            )

            resp = await webapp_update_profile(
                payload=req, db=session, tg_user={"id": 777888999}
            )
            self.assertEqual(resp.status_code, 200)

            data = json.loads(resp.body.decode("utf-8"))
            self.assertTrue(data.get("success"))
            self.assertEqual(data["user"]["full_name"], "سارا احمدی")
            self.assertEqual(data["user"]["preferred_currency"], "USD")

            # Bootstrap check
            boot_resp = await webapp_bootstrap(
                telegram_id="777888999", db=session, tg_user={"id": 777888999}
            )
            self.assertEqual(boot_resp.status_code, 200)

            boot_data = json.loads(boot_resp.body.decode("utf-8"))
            u = boot_data.get("user", {})
            self.assertEqual(u.get("full_name"), "سارا احمدی")
            self.assertEqual(u.get("phone_number"), "09191234567")
            self.assertEqual(u.get("address"), "تهران، ولنجک، کوچه بیستم، پلاک ۵")
            self.assertEqual(u.get("postal_code"), "1985712345")
            self.assertEqual(u.get("preferred_currency"), "USD")

    async def test_webapp_order_tracking(self):
        """Test webapp_get_orders retrieves customer's order history with tracking code and bank card info"""
        from app.web.routes.webapp import webapp_get_orders
        from app.models.card import BankCard
        import json

        async with get_session_context() as session:
            # 1. Create active bank card
            card = BankCard(
                bank_name="بانک سامان",
                cardholder_name="فروشگاه مانلی",
                card_number="6219861012345678",
                gateway_type="IRANIAN_CARD",
                is_active=True,
            )
            session.add(card)

            # 2. Create user
            user = User(telegram_id=555444333, full_name="خریدار محترم")
            session.add(user)
            await session.flush()

            # 3. Create pending payment order
            o1 = Order(
                order_number="ORD-PENDING-01",
                user_id=user.id,
                bank_card_id=card.id,
                total_amount_irr=1500000,
                status=OrderStatus.PENDING_PAYMENT.value,
                shipping_method_title="پست پیشتاز",
            )
            session.add(o1)
            await session.flush()

            it1 = OrderItem(
                order_id=o1.id,
                product_id=1,
                product_title="قلاده سگ",
                quantity=1,
                unit_price_irr=1500000,
                total_price_irr=1500000,
            )
            session.add(it1)

            # 4. Create shipped order with postal tracking code
            o2 = Order(
                order_number="ORD-SHIPPED-02",
                user_id=user.id,
                total_amount_irr=2800000,
                status=OrderStatus.SHIPPED.value,
                tracking_code="198765432100012345678911",
                shipping_method_title="پست پیشتاز",
            )
            session.add(o2)
            await session.flush()

            it2 = OrderItem(
                order_id=o2.id,
                product_id=2,
                product_title="تشویقی گربه",
                quantity=2,
                unit_price_irr=1400000,
                total_price_irr=2800000,
            )
            session.add(it2)
            await session.commit()

            # 5. Query webapp_get_orders
            resp = await webapp_get_orders(
                telegram_id="555444333", db=session, tg_user={"id": 555444333}
            )
            self.assertEqual(resp.status_code, 200)

            data = json.loads(resp.body.decode("utf-8"))
            self.assertTrue(data.get("success"))
            orders = data.get("orders", [])
            self.assertEqual(len(orders), 2)

            # Check shipped order (should be first or present)
            shipped = next(
                (o for o in orders if o["order_number"] == "ORD-SHIPPED-02"), None
            )
            self.assertIsNotNone(shipped)
            self.assertEqual(shipped["tracking_code"], "198765432100012345678911")
            self.assertEqual(shipped["status"], OrderStatus.SHIPPED.value)
            self.assertEqual(len(shipped["items"]), 1)
            self.assertEqual(shipped["items"][0]["product_title"], "تشویقی گربه")

            # Check pending order
            pending = next(
                (o for o in orders if o["order_number"] == "ORD-PENDING-01"), None
            )
            self.assertIsNotNone(pending)
            self.assertEqual(pending["status"], OrderStatus.PENDING_PAYMENT.value)
            self.assertIsNotNone(pending["bank_card"])
            self.assertEqual(pending["bank_card"]["bank_name"], "بانک سامان")
            self.assertEqual(pending["bank_card"]["cardholder_name"], "فروشگاه مانلی")


if __name__ == "__main__":
    unittest.main()
