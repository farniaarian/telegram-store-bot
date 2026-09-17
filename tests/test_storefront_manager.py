import unittest
from fastapi.testclient import TestClient
from sqlalchemy.future import select

from main import app
from app.config import settings
from app.database import init_db, get_session_context
from app.models.product import Category, Product
from app.services.storefront_settings import (
    get_storefront_settings,
    update_storefront_settings,
)


class TestStorefrontManager(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()
        async with get_session_context() as session:
            # Ensure at least one category exists
            cat_res = await session.execute(
                select(Category).where(Category.is_active == True)
            )
            cat = cat_res.scalars().first()
            if not cat:
                cat = Category(name="غذای گربه تستی", is_active=True)
                session.add(cat)
                await session.flush()
            self.test_category_id = cat.id
            self.test_category_name = cat.name

            # Ensure at least one product exists
            prod_res = await session.execute(
                select(Product).where(Product.is_active == True)
            )
            prod = prod_res.scalars().first()
            if not prod:
                prod = Product(
                    title="غذای خشک رویال کنین تست",
                    brand="Royal-Canin",
                    category_id=self.test_category_id,
                    price=450000,
                    stock_quantity=10,
                    is_active=True,
                )
                session.add(prod)
                await session.flush()
            self.test_product_id = prod.id
            self.test_brand_name = prod.brand or "Royal-Canin"

    async def test_service_defaults_and_updates(self):
        """Test storefront settings service defaults and update persistence"""
        async with get_session_context() as session:
            # 1. Fetch defaults
            cfg = await get_storefront_settings(session)
            self.assertIn("store_name", cfg)
            self.assertIn("hero_title", cfg)
            self.assertIn("announcement_text", cfg)

            # 2. Update settings
            await update_storefront_settings(
                session,
                {
                    "store_name": "پت شاپ رویایی تست",
                    "hero_title": "تخصصی‌ترین مرکز تغذیه تست",
                    "announcement_enabled": "true",
                    "announcement_text": "جشنواره ویژه تابستانه با تخفیف‌های استثنایی",
                },
            )

            # 3. Re-fetch and assert updated
            updated_cfg = await get_storefront_settings(session)
            self.assertEqual(updated_cfg["store_name"], "پت شاپ رویایی تست")
            self.assertEqual(updated_cfg["hero_title"], "تخصصی‌ترین مرکز تغذیه تست")
            self.assertEqual(
                updated_cfg["announcement_text"],
                "جشنواره ویژه تابستانه با تخفیف‌های استثنایی",
            )

    def test_admin_storefront_routes(self):
        """Test storefront admin UI access, auth guard, and POST updates"""
        with TestClient(app) as client:
            # 1. Unauthenticated access should redirect to login
            unauth_res = client.get("/admin/storefront", follow_redirects=False)
            self.assertIn(unauth_res.status_code, (302, 307))
            self.assertIn("/admin/login", unauth_res.headers.get("location", ""))

            # 2. Login as admin
            auth_res = client.post(
                "/admin/login",
                data={
                    "username": settings.WEB_ADMIN_USERNAME,
                    "password": settings.WEB_ADMIN_PASSWORD,
                },
                follow_redirects=False,
            )
            self.assertIn(auth_res.status_code, (302, 307))
            cookie_val = auth_res.cookies["store_admin_session"]

            # 3. Authenticated GET /admin/storefront
            mgr_page = client.get(
                "/admin/storefront", cookies={"store_admin_session": cookie_val}
            )
            self.assertEqual(mgr_page.status_code, 200)
            self.assertIn("مدیریت سایت فروشگاهی", mgr_page.text)
            self.assertIn("بنر هیرو و صفحه اصلی", mgr_page.text)
            self.assertIn("نوار اعلان بالای سایت", mgr_page.text)
            self.assertIn("هویت برند و اطلاعات تماس", mgr_page.text)
            self.assertIn("مزایای خرید و فوتر", mgr_page.text)

            # 4. POST /admin/storefront save new settings
            post_res = client.post(
                "/admin/storefront",
                data={
                    "store_name": "مانلی پت شاپ آنلاین",
                    "store_slogan": "تغذیه اصیل و سلامت",
                    "hero_badge": "🌟 تخفیف شگفت‌انگیز افتتاحیه",
                    "hero_title": "بهترین ملزومات برای سگ و گربه شما",
                    "hero_subtitle": "ارسال رایگان برای اولین خرید",
                    "hero_cta_primary_text": "خرید آنلاین کالاها",
                    "hero_cta_primary_link": "/products",
                    "hero_cta_secondary_text": "کالاهای تخفیف‌دار",
                    "hero_cta_secondary_link": "/products?sort=popular",
                    "announcement_enabled": "true",
                    "announcement_text": "🚀 تخفیف ۲۰ درصدی با کد WELCOME20",
                    "announcement_link": "/products",
                    "store_phone": "02188889999",
                    "store_address": "تهران، میدان ولیعصر",
                    "footer_about_text": "بزرگترین فروشگاه تخصصی غذای حیوانات خانگی",
                    "footer_copyright": "کلیه حقوق برای مانلی پت شاپ آنلاین محفوظ است",
                },
                cookies={"store_admin_session": cookie_val},
                follow_redirects=False,
            )
            self.assertIn(post_res.status_code, (302, 303, 307))
            self.assertIn("saved=1", post_res.headers.get("location", ""))

            # 5. Verify public storefront home reflects dynamic updates
            home_res = client.get("/")
            self.assertEqual(home_res.status_code, 200)
            self.assertIn("مانلی پت شاپ آنلاین", home_res.text)
            self.assertIn("تخفیف شگفت‌انگیز افتتاحیه", home_res.text)
            self.assertIn("بهترین ملزومات برای سگ و گربه شما", home_res.text)
            self.assertIn("ارسال رایگان برای اولین خرید", home_res.text)
            self.assertIn("🚀 تخفیف ۲۰ درصدی با کد WELCOME20", home_res.text)
            self.assertIn("02188889999", home_res.text)

    def test_storefront_navigation_and_category_views(self):
        """Test header segmented navigation, categories dropdown, and fix for 500 internal server error"""
        with TestClient(app) as client:
            # 1. Check Home page contains navigation segments
            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertIn("صفحه اصلی", home.text)
            self.assertIn("فروشگاه و محصولات", home.text)
            self.assertIn("دسته‌بندی‌ها", home.text)
            self.assertIn("پیگیری سفارش", home.text)

            # 2. Check Category URL does NOT return 500 error
            cat_url = f"/category/{self.test_category_id}"
            cat_res = client.get(cat_url)
            self.assertEqual(cat_res.status_code, 200)
            self.assertIn(self.test_category_name, cat_res.text)

            # 3. Check Brand URL does NOT return 500 error
            brand_res = client.get(f"/brand/{self.test_brand_name}")
            self.assertEqual(brand_res.status_code, 200)
            self.assertIn(self.test_brand_name, brand_res.text)

            # 4. Check domain loopback parameter ?storefront=1
            sf_param_res = client.get("/?storefront=1")
            self.assertEqual(sf_param_res.status_code, 200)
            self.assertIn("فروشگاه", sf_param_res.text)
