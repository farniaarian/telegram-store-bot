import unittest
import xml.etree.ElementTree as ET
from fastapi.testclient import TestClient
from sqlalchemy.future import select
from sqlalchemy import delete

from main import app
from app.config import settings
from app.database import init_db, get_session_context
from app.models.product import Product, Category
from app.models.shipping import ShippingMethod
from app.models.order import Order, OrderItem
from app.models.card import BankCard
from app.models.user import User
from app.services.seo import (
    persian_slugify,
    clean_description_meta,
    generate_product_schema,
    generate_website_schema,
    generate_breadcrumb_schema,
    generate_sitemap_xml
)


class TestStorefrontSEO(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()
        async with get_session_context() as session:
            # Cleanup test orders and products
            await session.execute(delete(OrderItem))
            await session.execute(delete(Order))

            # Ensure Category
            cat_res = await session.execute(select(Category).where(Category.name == "غذای سگ"))
            cat = cat_res.scalars().first()
            if not cat:
                cat = Category(name="غذای سگ")
                session.add(cat)
                await session.flush()
            self.category_id = cat.id

            # Ensure BankCard
            card_res = await session.execute(select(BankCard).where(BankCard.is_active == True))
            card = card_res.scalars().first()
            if not card:
                card = BankCard(
                    gateway_type="IRANIAN_CARD",
                    card_number="6037991812345678",
                    cardholder_name="فروشگاه تست",
                    bank_name="بانک ملی",
                    is_active=True
                )
                session.add(card)
                await session.flush()
            self.card_id = card.id

            # Ensure Shipping Method
            s_res = await session.execute(select(ShippingMethod).where(ShippingMethod.is_active == True))
            ship = s_res.scalars().first()
            if not ship:
                ship = ShippingMethod(
                    title="پست پیشتاز سراسری",
                    cost_irr=40000,
                    is_active=True
                )
                session.add(ship)
                await session.flush()
            self.shipping_id = ship.id

            # Ensure Test Product
            p_res = await session.execute(select(Product).where(Product.title == "غذای خشک سگ رویال کنین مدل مکسی ادالت"))
            prod = p_res.scalars().first()
            if not prod:
                prod = Product(
                    title="غذای خشک سگ رویال کنین مدل مکسی ادالت",
                    description="غذای خشک مخصوص سگ های نژاد بزرگ با بالاترین کیفیت فرانسوی",
                    base_price_usd=25.0,
                    current_price_irr=2500000,
                    stock_quantity=50,
                    is_active=True,
                    category_id=self.category_id,
                    brand="Royal Canin"
                )
                session.add(prod)
                await session.flush()
            else:
                prod.stock_quantity = 50
                prod.is_active = True
                prod.current_price_irr = 2500000
            self.product_id = prod.id
            self.product_title = prod.title
            await session.commit()

        self.client = TestClient(app)

    def test_seo_utility_functions(self):
        # 1. Persian Slugify
        slug = persian_slugify("غذای خشک سگ - رویال کنین مدل Maxi Adult 2026!")
        self.assertIn("غذای-خشک-سگ", slug)
        self.assertIn("رویال-کنین", slug)
        self.assertIn("maxi-adult-2026", slug)

        # 2. Clean Meta Description
        clean = clean_description_meta("<p>سلام این <strong>توضیحات</strong> تستی است.</p>", max_length=30)
        self.assertNotIn("<p>", clean)
        self.assertNotIn("<strong>", clean)
        self.assertTrue(len(clean) <= 33)  # with ellipsis

        # 3. Product Schema
        class DummyProd:
            id = 1
            title = "محصول تست"
            description = "توضیح کوتاه"
            current_price_irr = 1000000
            stock_quantity = 5
            image_url = "/uploads/test.jpg"
            brand = "تست برند"
            category = None

        schema = generate_product_schema(DummyProd(), "https://shop.example.com")
        self.assertEqual(schema["@type"], "Product")
        self.assertEqual(schema["name"], "محصول تست")
        self.assertEqual(schema["offers"]["price"], "1000000")
        self.assertEqual(schema["offers"]["availability"], "https://schema.org/InStock")

        # 4. Breadcrumb Schema
        bc = generate_breadcrumb_schema([("خانه", "https://shop.example.com"), ("محصولات", "https://shop.example.com/products")])
        self.assertEqual(bc["@type"], "BreadcrumbList")
        self.assertEqual(len(bc["itemListElement"]), 2)

    def test_storefront_home_page_rendering(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        content = res.text
        self.assertIn("<!DOCTYPE html>", content)
        # Check SEO meta tags
        self.assertIn('property="og:title"', content)
        self.assertIn('name="description"', content)
        self.assertIn('application/ld+json', content)
        # Check Storefront Elements
        self.assertTrue("Cart" in content or "سبد خرید" in content)
        self.assertTrue("Track" in content or "پیگیری" in content)

    def test_storefront_products_catalog(self):
        res = self.client.get("/products")
        self.assertEqual(res.status_code, 200)
        self.assertTrue("Catalog" in res.text or "Products" in res.text or "محصولات" in res.text)
        self.assertIn(self.product_title, res.text)

        # Filter by search
        res_search = self.client.get("/products?q=رویال")
        self.assertEqual(res_search.status_code, 200)
        self.assertIn(self.product_title, res_search.text)

        # Filter by category
        res_cat = self.client.get(f"/products?cat={self.category_id}")
        self.assertEqual(res_cat.status_code, 200)
        self.assertIn(self.product_title, res_cat.text)

    def test_storefront_product_detail_and_persian_slug(self):
        # Numeric ID route
        res1 = self.client.get(f"/product/{self.product_id}")
        self.assertEqual(res1.status_code, 200)
        self.assertIn(self.product_title, res1.text)
        self.assertIn("schema.org", res1.text)
        self.assertIn('"@type": "Product"', res1.text)

        # Persian slug route
        slug = persian_slugify(self.product_title)
        res2 = self.client.get(f"/product/{self.product_id}-{slug}")
        self.assertEqual(res2.status_code, 200)
        self.assertIn(self.product_title, res2.text)

    def test_sitemap_and_robots(self):
        # Test /sitemap.xml
        res_sm = self.client.get("/sitemap.xml")
        self.assertEqual(res_sm.status_code, 200)
        self.assertIn("application/xml", res_sm.headers.get("content-type", ""))
        self.assertIn("<urlset", res_sm.text)
        self.assertIn(f"/product/{self.product_id}", res_sm.text)

        # Test /robots.txt
        res_rb = self.client.get("/robots.txt")
        self.assertEqual(res_rb.status_code, 200)
        self.assertIn("Disallow: /admin/", res_rb.text)
        self.assertIn("Sitemap:", res_rb.text)

    async def test_storefront_web_checkout_and_tracking(self):
        order_payload = {
            "customer_name": "خریدار وب تستی",
            "phone": "09129998877",
            "address": "تهران، خیابان ولیعصر، کوچه بهار، پلاک ۱۰",
            "postal_code": "1999912345",
            "shipping_method_id": self.shipping_id,
            "items": [
                {
                    "product_id": self.product_id,
                    "quantity": 2
                }
            ],
            "customer_notes": "لطفا قبل از ارسال هماهنگ شود"
        }

        # Submit order via storefront API
        res = self.client.post("/api/store/order", json=order_payload)
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data.get("success"))
        order_number = data.get("order_number")
        self.assertTrue(order_number.startswith("ORD-"))
        self.assertIsNotNone(data.get("card_number"))

        # Verify stock decreased by 2 (50 - 2 = 48)
        async with get_session_context() as session:
            p = await session.get(Product, self.product_id)
            self.assertEqual(p.stock_quantity, 48)

        # Check order success page
        res_success = self.client.get(f"/order/success/{order_number}")
        self.assertEqual(res_success.status_code, 200)
        self.assertIn(order_number, res_success.text)
        self.assertTrue("Payment" in res_success.text or "کارت به کارت" in res_success.text or "Order" in res_success.text)

        # Track order by order_number
        res_track = self.client.get(f"/order-track?query={order_number}")
        self.assertEqual(res_track.status_code, 200)
        self.assertIn(order_number, res_track.text)
        self.assertIn("خریدار وب تستی", res_track.text)

    def test_domain_routing_middleware(self):
        # When request comes on ADMIN_DOMAIN, root "/" redirects to /admin/dashboard
        orig_admin_domain = settings.ADMIN_DOMAIN
        try:
            settings.ADMIN_DOMAIN = "bot.testdomain.com"
            res_admin_host = self.client.get("/", headers={"host": "bot.testdomain.com"}, follow_redirects=False)
            self.assertEqual(res_admin_host.status_code, 302)
            self.assertEqual(res_admin_host.headers.get("location"), "/admin/dashboard")

            # When request comes on another host (storefront), root "/" serves storefront home
            res_store_host = self.client.get("/", headers={"host": "shop.testdomain.com"})
            self.assertEqual(res_store_host.status_code, 200)
            self.assertTrue("Cart" in res_store_host.text or "سبد خرید" in res_store_host.text)
        finally:
            settings.ADMIN_DOMAIN = orig_admin_domain
