import unittest
from fastapi.testclient import TestClient
from sqlalchemy.future import select

from main import app
from app.config import settings
from app.database import init_db, get_session_context
from app.models.product import Brand


class TestTaxonomyAndResponsiveness(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()
        async with get_session_context() as session:
            # Check default brand seeding
            res = await session.execute(select(Brand))
            self.brands = res.scalars().all()

    def test_default_brand_seeding(self):
        """Verify default brands are seeded into the database"""
        self.assertGreaterEqual(len(self.brands), 8)
        brand_names = [b.name for b in self.brands]
        self.assertIn("برند نمونه الف", brand_names)
        self.assertIn("برند نمونه ب", brand_names)

    def test_placeholder_image_accessible(self):
        """Verify fallback product image exists and responds with 200"""
        with TestClient(app) as client:
            res = client.get("/static/images/default-product.png")
            self.assertEqual(res.status_code, 200)
            self.assertIn("image/png", res.headers.get("content-type", ""))

    def test_taxonomy_admin_flow(self):
        """Test full CRUD operations for categories and brands in admin panel"""
        with TestClient(app) as client:
            # 1. Login to admin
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

            # 2. Access /admin/taxonomy
            tax_page = client.get("/admin/taxonomy", cookies=cookies)
            self.assertEqual(tax_page.status_code, 200)
            self.assertIn("مدیریت دسته‌بندی‌ها و برندها", tax_page.text)
            self.assertIn("مدیریت دسته‌بندی‌ها", tax_page.text)
            self.assertIn("مدیریت برندها", tax_page.text)

            # 3. Create a new Category
            create_cat = client.post(
                "/admin/categories/create",
                data={
                    "name": "دسته‌بندی آزمایشی ضد آلرژی",
                    "slug": "anti-allergy-test",
                    "icon": "🌿",
                },
                cookies=cookies,
                follow_redirects=False,
            )
            self.assertIn(create_cat.status_code, (302, 303, 307))

            # Verify category created in database
            with TestClient(app) as verify_client:
                tax_page2 = verify_client.get("/admin/taxonomy", cookies=cookies)
                self.assertIn("دسته‌بندی آزمایشی ضد آلرژی", tax_page2.text)

            # 4. Create a new Brand
            create_brand = client.post(
                "/admin/brands/create",
                data={
                    "name": "برند اکسترا پرمیوم",
                    "slug": "extra-premium-test",
                    "description": "تست برند باکیفیت",
                },
                cookies=cookies,
                follow_redirects=False,
            )
            self.assertIn(create_brand.status_code, (302, 303, 307))

            tax_page3 = client.get("/admin/taxonomy", cookies=cookies)
            self.assertIn("برند اکسترا پرمیوم", tax_page3.text)

            # 5. Sync brands from products
            sync_res = client.post(
                "/admin/brands/sync", cookies=cookies, follow_redirects=False
            )
            self.assertIn(sync_res.status_code, (302, 303, 307))

    def test_storefront_responsiveness_and_sliders(self):
        """Test storefront template structure for sliders, responsive catalog, and mobile drawer"""
        with TestClient(app) as client:
            # 1. Home page horizontal slider structure
            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertIn("product-slider-wrapper", home.text)
            self.assertIn("product-slider-track", home.text)
            self.assertIn("product-slider-item", home.text)
            self.assertIn("slider-arrow", home.text)
            self.assertIn("category-slider-track", home.text)
            self.assertIn("category-slider-card", home.text)
            self.assertIn("brands-scroll-track", home.text)
            self.assertIn("mobile-bottom-bar", home.text)

            # 2. Products catalog page responsive structure
            products = client.get("/products")
            self.assertEqual(products.status_code, 200)
            self.assertIn("catalog-layout", products.text)
            self.assertIn("catalog-sidebar", products.text)
            self.assertIn("catalog-products-grid", products.text)
            self.assertIn("mobile-filter-bar", products.text)
            self.assertIn("catalog-filter-backdrop", products.text)
            self.assertIn("toggleCatalogFilters", products.text)

            # 3. Cart drawer structure & mobile overlay isolation
            self.assertIn("drawer-checkout-btn", home.text)
            self.assertIn("تکمیل و ثبت نهایی سفارش", home.text)
            self.assertIn("cart-drawer-open", home.text)
            self.assertIn("100dvh", home.text)
            self.assertIn("z-index: 2101", home.text)

    def test_enamad_and_trust_badges_flow(self):
        """Test Enamad and trust badges configuration, HTML snippet preservation, and visibility toggle"""
        with TestClient(app) as client:
            # 1. Login to admin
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

            # 2. Configure Enamad and custom badge with toggle ON
            test_enamad = '<a id="enamad-test-badge" referrerpolicy="origin" target="_blank" href="https://trustseal.enamad.ir/?id=99999"><img src="https://trustseal.enamad.ir/logo.aspx?id=99999"></a>'
            test_custom_html = (
                '<div id="custom-cert-block">گواهی استاندارد بین‌المللی ISO</div>'
            )
            payload_enabled = {
                "trust_badges_enabled": "true",
                "trust_badges_title": "نمادها و افتخارات رسمی",
                "enamad_code": test_enamad,
                "custom_trust_html": test_custom_html,
                "trust_security_text": "خرید امن با درگاه شاپرک و ضمانت اصالت",
            }
            save_res = client.post(
                "/admin/storefront",
                data=payload_enabled,
                cookies=cookies,
                follow_redirects=False,
            )
            self.assertIn(save_res.status_code, (302, 303, 307))

            # 3. Check storefront footer when badges are ENABLED
            home_page = client.get("/")
            self.assertEqual(home_page.status_code, 200)
            self.assertIn("نمادها و افتخارات رسمی", home_page.text)
            self.assertIn('id="enamad-test-badge"', home_page.text)
            self.assertIn('id="custom-cert-block"', home_page.text)
            self.assertIn("خرید امن با درگاه شاپرک و ضمانت اصالت", home_page.text)

            # 4. Turn toggle OFF (omitting trust_badges_enabled from form submission)
            payload_disabled = {
                "trust_badges_title": "نمادها و افتخارات رسمی",
                "enamad_code": test_enamad,
                "custom_trust_html": test_custom_html,
            }
            save_res_off = client.post(
                "/admin/storefront",
                data=payload_disabled,
                cookies=cookies,
                follow_redirects=False,
            )
            self.assertIn(save_res_off.status_code, (302, 303, 307))

            # 5. Check storefront footer when badges are DISABLED
            home_page_disabled = client.get("/")
            self.assertEqual(home_page_disabled.status_code, 200)
            # The badges column and snippet must NOT be rendered
            self.assertNotIn('id="enamad-test-badge"', home_page_disabled.text)
            self.assertNotIn("نمادها و افتخارات رسمی", home_page_disabled.text)

    def test_product_filters_with_empty_and_valid_values(self):
        """Verify that empty strings in query parameters (e.g. category_id=) do not raise int_parsing 422 errors"""
        with TestClient(app) as client:
            # 1. Login to admin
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

            # 2. Test the exact URL that caused the user's error:
            # /admin/products?search=&category_id=&brand=&stock_status=low&product_type=
            res = client.get(
                "/admin/products?search=&category_id=&brand=&stock_status=low&product_type=",
                cookies=cookies,
            )
            self.assertEqual(res.status_code, 200)
            self.assertIn("لیست محصولات فروشگاه", res.text)
            self.assertNotIn("int_parsing", res.text)

            # 3. Test with a valid category_id as integer in query
            res_cat = client.get(
                "/admin/products?search=&category_id=1&brand=&stock_status=&product_type=",
                cookies=cookies,
            )
            self.assertEqual(res_cat.status_code, 200)

            # 4. Test excel export with empty category_id
            res_export = client.get(
                "/admin/products/export?category_id=&brand=", cookies=cookies
            )
            self.assertEqual(res_export.status_code, 200)

            # 5. Test storefront public catalog with empty category_id and in_stock
            res_store = client.get("/products?search=&category_id=&in_stock=&brand=")
            self.assertEqual(res_store.status_code, 200)
