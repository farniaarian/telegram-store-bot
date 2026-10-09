import unittest
from fastapi.testclient import TestClient
from sqlalchemy.future import select

from main import app
from app.database import init_db, get_session_context
from app.models.wishlist import WishlistItem
from app.models.product import Product, Category
from app.models.user import User, CustomerType
from app.bot.keyboards.reply import get_main_reply_keyboard
from app.bot.keyboards.inline import get_product_detail_keyboard


class TestWishlistAndResponsiveness(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()
        async with get_session_context() as session:
            # Ensure a test category and product exist
            cat_res = await session.execute(select(Category).limit(1))
            cat = cat_res.scalar_one_or_none()
            if not cat:
                cat = Category(name="دسته تست علاقه‌مندی", slug="test-wishlist-cat")
                session.add(cat)
                await session.flush()

            prod_res = await session.execute(select(Product).limit(1))
            prod = prod_res.scalar_one_or_none()
            if not prod:
                prod = Product(
                    title="کالای تستی علاقه‌مندی",
                    slug="test-wishlist-prod",
                    category_id=cat.id,
                    current_price_irr=150000,
                    stock_quantity=10,
                    is_active=True,
                )
                session.add(prod)
                await session.flush()
            self.test_product_id = prod.id

            # Ensure a test user exists
            user_res = await session.execute(
                select(User).where(User.telegram_id == 888777666)
            )
            user = user_res.scalar_one_or_none()
            if not user:
                user = User(
                    telegram_id=888777666,
                    full_name="کاربر تست",
                    username="test_wishlist_user",
                    customer_type=CustomerType.RETAIL.value,
                )
                session.add(user)
                await session.flush()
            self.test_user_id = user.id
            self.test_telegram_id = user.telegram_id
            await session.commit()

    async def test_wishlist_model_and_persistence(self):
        """Test creating, querying, and deleting a WishlistItem"""
        async with get_session_context() as session:
            # Clean up prior if any
            res = await session.execute(
                select(WishlistItem).where(
                    WishlistItem.user_id == self.test_user_id,
                    WishlistItem.product_id == self.test_product_id,
                )
            )
            for item in res.scalars().all():
                await session.delete(item)
            await session.commit()

            # Add new item
            new_item = WishlistItem(
                user_id=self.test_user_id, product_id=self.test_product_id
            )
            session.add(new_item)
            await session.commit()

            # Query back
            q_res = await session.execute(
                select(WishlistItem).where(
                    WishlistItem.user_id == self.test_user_id,
                    WishlistItem.product_id == self.test_product_id,
                )
            )
            found = q_res.scalar_one_or_none()
            self.assertIsNotNone(found)
            self.assertEqual(found.product_id, self.test_product_id)

            # Cleanup
            await session.delete(found)
            await session.commit()

    def test_storefront_wishlist_page_and_header_ui(self):
        """Verify Storefront wishlist page renders and header search subheader exists"""
        with TestClient(app) as client:
            # 1. Access /wishlist page
            res = client.get("/wishlist")
            self.assertEqual(res.status_code, 200)
            self.assertTrue("علاقه‌مندی" in res.text or "Wishlist" in res.text)
            self.assertIn("wishlist-products-grid", res.text)

            # 2. Check header search subheader in base template
            home_res = client.get("/")
            self.assertEqual(home_res.status_code, 200)
            self.assertIn("search-subheader-section", home_res.text)
            self.assertIn("header-wishlist-badge", home_res.text)
            self.assertIn("/wishlist", home_res.text)

    def test_storefront_wishlist_api_guest(self):
        """Test guest user toggle and product hydration endpoints"""
        with TestClient(app) as client:
            # Toggle product as guest (handled in localStorage by client)
            toggle_res = client.post(
                "/api/wishlist/toggle", json={"product_id": self.test_product_id}
            )
            self.assertEqual(toggle_res.status_code, 200)
            data = toggle_res.json()
            self.assertTrue(data["success"])
            self.assertTrue(data.get("is_guest", False))

            # Query product details by ids for hydration
            prod_res = client.get(f"/api/wishlist/products?ids={self.test_product_id}")
            self.assertEqual(prod_res.status_code, 200)
            prods = prod_res.json().get("products", [])
            self.assertGreaterEqual(len(prods), 1)
            self.assertEqual(prods[0]["id"], self.test_product_id)

    def test_storefront_wishlist_api_authenticated(self):
        """Test logged-in customer wishlist database toggle and sync"""
        from app.web.routes.customer_auth import (
            CUSTOMER_COOKIE_NAME,
            generate_customer_session_token,
        )

        token = generate_customer_session_token(self.test_user_id)
        with TestClient(app) as client:
            client.cookies.set(CUSTOMER_COOKIE_NAME, token)

            # 1. Toggle product into DB wishlist
            toggle_res = client.post(
                "/api/wishlist/toggle", json={"product_id": self.test_product_id}
            )
            self.assertEqual(toggle_res.status_code, 200)
            data = toggle_res.json()
            self.assertTrue(data["success"])
            self.assertTrue(data["in_wishlist"])

            # 2. Get customer wishlist
            get_res = client.get("/api/wishlist")
            self.assertEqual(get_res.status_code, 200)
            self.assertIn(self.test_product_id, get_res.json().get("wishlist_ids", []))

            # 3. Untoggle product
            toggle_res2 = client.post(
                "/api/wishlist/toggle", json={"product_id": self.test_product_id}
            )
            self.assertEqual(toggle_res2.status_code, 200)
            data2 = toggle_res2.json()
            self.assertFalse(data2["in_wishlist"])

    def test_webapp_wishlist_toggle_and_bootstrap(self):
        """Test WebApp toggle endpoint and bootstrap wishlist_ids payload"""
        with TestClient(app) as client:
            # 1. Bootstrap for this user
            boot_res = client.get(
                f"/api/webapp/bootstrap?telegram_id={self.test_telegram_id}"
            )
            self.assertEqual(boot_res.status_code, 200)
            boot_data = boot_res.json()
            self.assertIn("wishlist_ids", boot_data)

            # 2. Toggle via WebApp endpoint
            w_res = client.post(
                "/api/webapp/wishlist/toggle",
                json={
                    "product_id": self.test_product_id,
                    "telegram_id": self.test_telegram_id,
                },
            )
            self.assertEqual(w_res.status_code, 200)
            w_data = w_res.json()
            self.assertTrue(w_data["success"])
            self.assertTrue(w_data["in_wishlist"])
            self.assertIn(self.test_product_id, w_data["wishlist_ids"])

            # 3. Verify in bootstrap
            boot_res2 = client.get(
                f"/api/webapp/bootstrap?telegram_id={self.test_telegram_id}"
            )
            self.assertEqual(boot_res2.status_code, 200)
            self.assertIn(self.test_product_id, boot_res2.json()["wishlist_ids"])

            # 4. Untoggle
            w_res2 = client.post(
                "/api/webapp/wishlist/toggle",
                json={
                    "product_id": self.test_product_id,
                    "telegram_id": self.test_telegram_id,
                },
            )
            self.assertEqual(w_res2.status_code, 200)
            self.assertFalse(w_res2.json()["in_wishlist"])

    def test_telegram_bot_wishlist_keyboards(self):
        """Verify bot reply keyboard and inline keyboard include wishlist options"""
        # Reply keyboard
        reply_kb = get_main_reply_keyboard(is_admin=False)
        all_buttons = [btn.text for row in reply_kb.keyboard for btn in row]
        self.assertTrue(any("Mini App" in btn or "فروشگاه" in btn for btn in all_buttons))
        self.assertTrue("💬 پشتیبانی و تیکت آنلاین" in all_buttons or "💬 Online Support & Tickets" in all_buttons)

        # Inline product detail keyboard
        dummy_prod = Product(
            id=999,
            title="کالای تستی کیبورد",
            current_price_irr=100000,
            stock_quantity=5,
            is_active=True,
            is_catalog=False,
        )

        # Not wishlisted state
        kb_not_wished = get_product_detail_keyboard(
            dummy_prod, in_cart_qty=0, is_wishlisted=False
        )
        inline_texts = [
            btn.text for row in kb_not_wished.inline_keyboard for btn in row
        ]
        self.assertTrue("❤️ افزودن به علاقه‌مندی‌ها" in inline_texts or "❤️ Add to Wishlist" in inline_texts)

        # Wishlisted state
        kb_wished = get_product_detail_keyboard(
            dummy_prod, in_cart_qty=0, is_wishlisted=True
        )
        inline_texts_wished = [
            btn.text for row in kb_wished.inline_keyboard for btn in row
        ]
        self.assertTrue("💔 حذف از علاقه‌مندی‌ها" in inline_texts_wished or "💔 Remove from Wishlist" in inline_texts_wished)

    def test_admin_css_responsiveness(self):
        """Verify admin CSS fixes and mobile breakpoints"""
        with TestClient(app) as client:
            css_res = client.get("/static/css/style.css")
            self.assertEqual(css_res.status_code, 200)
            css_text = css_res.text

            # Check that @media (max-width: 992px) resets main-wrapper right margin
            self.assertIn("@media (max-width: 992px)", css_text)
            self.assertIn("margin-right: 0 !important;", css_text)

            # Check table scrolling rules
            self.assertIn("min-width: 650px;", css_text)
