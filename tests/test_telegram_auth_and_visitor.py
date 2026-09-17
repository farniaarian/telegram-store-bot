import hmac
import hashlib
import time
import unittest
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from fastapi.testclient import TestClient

from app.database import Base, get_db
from app.models.user import User, CustomerType
from app.models.product import Product, ProductVariation
from app.models.order import Order, OrderStatus
from app.models.wallet import WalletTransaction, WalletTransactionType
from app.services.gamification import (
    convert_loyalty_points_to_wallet,
    award_loyalty_points,
    get_loyalty_config,
)
from app.web.routes.customer_auth import (
    generate_customer_session_token,
    verify_customer_session_token,
    verify_telegram_authorization,
    CUSTOMER_COOKIE_NAME,
)
from main import app


class TestTelegramAuthAndVisitor(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
        self.session_factory = async_sessionmaker(
            self.engine, expire_on_commit=False, class_=AsyncSession
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        # Override get_db dependency in FastAPI app
        async def override_get_db():
            async with self.session_factory() as session:
                yield session

        app.dependency_overrides[get_db] = override_get_db
        self.client = TestClient(app)

    async def asyncTearDown(self):
        app.dependency_overrides.clear()
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await self.engine.dispose()

    async def test_user_visitor_role_properties(self):
        """Test Visitor customer type, is_visitor property, and role titles"""
        async with self.session_factory() as session:
            visitor = User(
                telegram_id=111111,
                username="test_visitor",
                full_name="ویزیتور تستی",
                customer_type=CustomerType.VISITOR.value,
            )
            wholesale = User(
                telegram_id=222222,
                username="test_wholesale",
                full_name="عمده فروش تستی",
                customer_type=CustomerType.WHOLESALE.value,
            )
            retail = User(
                telegram_id=333333,
                username="test_retail",
                full_name="مشتری عادی",
                customer_type=CustomerType.RETAIL.value,
            )
            session.add_all([visitor, wholesale, retail])
            await session.commit()

            self.assertTrue(visitor.is_visitor)
            self.assertFalse(visitor.is_wholesale)
            self.assertEqual(visitor.role_title_fa, "ویزیتور / بازاریاب")

            self.assertFalse(wholesale.is_visitor)
            self.assertTrue(wholesale.is_wholesale)
            self.assertEqual(wholesale.role_title_fa, "همکار / عمده‌فروش")

            self.assertFalse(retail.is_visitor)
            self.assertFalse(retail.is_wholesale)
            self.assertEqual(retail.role_title_fa, "مشتری عادی")

    async def test_product_and_variation_visitor_pricing(self):
        """Test dedicated visitor pricing on products and variations"""
        async with self.session_factory() as session:
            prod = Product(
                title="محصول آزمایشی ویزیتور",
                current_price_irr=1000000,
                wholesale_price_irr=850000,
                visitor_price_irr=800000,
                stock_quantity=50,
                is_active=True,
            )
            session.add(prod)
            await session.commit()
            await session.refresh(prod)

            # Retail price
            self.assertEqual(
                prod.get_effective_price(is_wholesale=False, is_visitor=False), 1000000
            )
            # Wholesale price
            self.assertEqual(
                prod.get_effective_price(is_wholesale=True, is_visitor=False), 850000
            )
            # Visitor price takes precedence for visitor
            self.assertEqual(
                prod.get_effective_price(is_wholesale=False, is_visitor=True), 800000
            )
            self.assertEqual(
                prod.get_effective_price(is_wholesale=True, is_visitor=True), 800000
            )

            # Product Variation test
            var = ProductVariation(
                product_id=prod.id,
                title="طعم سیب ۲۵۰ گرم",
                current_price_irr=500000,
                wholesale_price_irr=420000,
                visitor_price_irr=390000,
                stock_quantity=20,
                is_active=True,
            )
            session.add(var)
            await session.commit()
            await session.refresh(var)

            self.assertEqual(
                var.get_effective_price(is_wholesale=False, is_visitor=False), 500000
            )
            self.assertEqual(
                var.get_effective_price(is_wholesale=True, is_visitor=False), 420000
            )
            self.assertEqual(
                var.get_effective_price(is_wholesale=False, is_visitor=True), 390000
            )

    async def test_telegram_widget_hmac_verification(self):
        """Test official Telegram Login Widget cryptographic HMAC verification"""
        bot_token = "123456789:ABCDefGhIJKlmNoPQRsTUVwxyZ"
        current_time = int(time.time())

        # Construct valid payload
        auth_data = {
            "id": 987654321,
            "first_name": "Arian",
            "username": "arian_test",
            "auth_date": current_time,
        }

        # Telegram HMAC spec
        data_check_string = "\n".join(
            f"{k}={auth_data[k]}" for k in sorted(auth_data.keys())
        )
        secret_key = hashlib.sha256(bot_token.encode()).digest()
        calc_hash = hmac.new(
            secret_key, data_check_string.encode(), hashlib.sha256
        ).hexdigest()

        auth_data_with_hash = dict(auth_data)
        auth_data_with_hash["hash"] = calc_hash

        # Valid auth data
        self.assertTrue(verify_telegram_authorization(auth_data_with_hash, bot_token))

        # Tampered auth data
        tampered = dict(auth_data_with_hash)
        tampered["first_name"] = "Attacker"
        self.assertFalse(verify_telegram_authorization(tampered, bot_token))

        # Stale auth data (> 24 hours)
        stale = dict(auth_data)
        stale["auth_date"] = current_time - 90000
        stale_check = "\n".join(f"{k}={stale[k]}" for k in sorted(stale.keys()))
        stale_hash = hmac.new(
            secret_key, stale_check.encode(), hashlib.sha256
        ).hexdigest()
        stale["hash"] = stale_hash
        self.assertFalse(verify_telegram_authorization(stale, bot_token))

    async def test_customer_signed_session_token(self):
        """Test customer session token creation and tamper resistance"""
        user_id = 42
        token = generate_customer_session_token(user_id)
        self.assertIsNotNone(token)

        extracted_id = verify_customer_session_token(token)
        self.assertEqual(extracted_id, user_id)

        # Tampered token
        tampered_token = token[:-4] + "AAAA"
        self.assertIsNone(verify_customer_session_token(tampered_token))

    async def test_points_to_wallet_conversion(self):
        """Test converting loyalty points to cash balance in wallet"""
        async with self.session_factory() as session:
            user = User(
                telegram_id=555555,
                username="points_user",
                full_name="کاربر امتیاز",
                wallet_balance_irr=50000,
                loyalty_points=25,
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)

            cfg = await get_loyalty_config(session)
            point_value = cfg["point_value_irr"]  # default 1,000 Tomans

            # Convert all points
            (
                success,
                msg,
                converted,
                credited_irr,
            ) = await convert_loyalty_points_to_wallet(db=session, user_id=user.id)

            self.assertTrue(success)
            self.assertEqual(converted, 25)
            self.assertEqual(credited_irr, 25 * point_value)

            await session.refresh(user)
            self.assertEqual(user.loyalty_points, 0)
            self.assertEqual(user.wallet_balance_irr, 50000 + (25 * point_value))

            # Verify transaction history
            tx_res = await session.execute(
                select(WalletTransaction).where(
                    WalletTransaction.user_id == user.id,
                    WalletTransaction.transaction_type
                    == WalletTransactionType.REDEEM_POINTS.value,
                )
            )
            tx = tx_res.scalar_one_or_none()
            self.assertIsNotNone(tx)
            self.assertEqual(tx.amount_irr, 25 * point_value)

    async def test_subuser_order_awards_referral_points(self):
        """Test that sub-user purchases award loyalty points to the referrer/visitor"""
        async with self.session_factory() as session:
            visitor = User(
                telegram_id=777000,
                username="lead_visitor",
                full_name="سرپرست ویزیتور",
                customer_type=CustomerType.VISITOR.value,
                loyalty_points=0,
            )
            session.add(visitor)
            await session.commit()
            await session.refresh(visitor)

            # Sub-user referred by visitor
            sub_user = User(
                telegram_id=888000,
                username="customer_sub",
                full_name="مشتری زیرمجموعه",
                referrer_id=visitor.id,
                loyalty_points=0,
            )
            session.add(sub_user)
            await session.commit()
            await session.refresh(sub_user)

            # Create and approve sub-user order for 500,000 Tomans
            order = Order(
                order_number="ORD-VISIT-001",
                user_id=sub_user.id,
                total_amount_irr=500000,
                status=OrderStatus.APPROVED.value,
            )
            session.add(order)
            await session.commit()
            await session.refresh(order)

            # Award points for this order with bot.send_message mocked
            from unittest.mock import patch, AsyncMock

            with patch("app.bot.bot_instance.bot.send_message", new_callable=AsyncMock):
                pts = await award_loyalty_points(session, order.id)

            await session.refresh(visitor)
            await session.refresh(sub_user)

            # Both sub-user and referrer visitor should have received points
            self.assertGreater(sub_user.loyalty_points, 0)
            self.assertGreater(visitor.loyalty_points, 0)

    async def test_custom_visitor_reward_rate(self):
        """Test customized visitor spend per point and points per unit"""
        async with self.session_factory() as session:
            from app.services.gamification import set_loyalty_config

            # Set: for every 50,000 Tomans, visitor gets 2 points
            await set_loyalty_config(
                db=session,
                enabled=True,
                spend_per_point_irr=100000,
                point_value_irr=1000,
                referral_bonus_points=0,
                min_redeem_points=1,
                visitor_spend_per_point_irr=50000,
                visitor_points_per_unit=2,
            )

            visitor = User(
                telegram_id=99911100,
                username="custom_rate_visitor",
                full_name="ویزیتور با نرخ سفارشی",
                customer_type=CustomerType.VISITOR.value,
                loyalty_points=0,
            )
            session.add(visitor)
            await session.commit()
            await session.refresh(visitor)

            sub_user = User(
                telegram_id=99922200,
                username="sub_custom",
                full_name="زیرمجموعه تست",
                referrer_id=visitor.id,
                loyalty_points=0,
            )
            session.add(sub_user)
            await session.commit()
            await session.refresh(sub_user)

            # Sub-user order of 300,000 Tomans
            # 300,000 / 50,000 = 6 units * 2 points = 12 points
            order = Order(
                order_number="ORD-CUSTOM-RATE-001",
                user_id=sub_user.id,
                total_amount_irr=300000,
                status=OrderStatus.APPROVED.value,
            )
            session.add(order)
            await session.commit()

            from unittest.mock import patch, AsyncMock

            with patch("app.bot.bot_instance.bot.send_message", new_callable=AsyncMock):
                await award_loyalty_points(session, order.id)

            await session.refresh(visitor)
            self.assertEqual(visitor.loyalty_points, 12)

    async def test_my_account_page_and_convert_api_with_session(self):
        """Test storefront customer account dashboard and AJAX points conversion endpoint"""
        async with self.session_factory() as session:
            customer = User(
                telegram_id=999111,
                username="account_tester",
                full_name="تستر حساب کاربری",
                customer_type=CustomerType.VISITOR.value,
                wallet_balance_irr=10000,
                loyalty_points=10,
            )
            session.add(customer)
            await session.commit()
            await session.refresh(customer)

            # Sub-user under this visitor
            su = User(
                telegram_id=999222,
                username="sub_buyer",
                full_name="زیرمجموعه خریدار",
                referrer_id=customer.id,
            )
            session.add(su)
            await session.commit()
            await session.refresh(su)

            # Order for sub-user
            su_order = Order(
                order_number="ORD-SUB-99",
                user_id=su.id,
                total_amount_irr=300000,
                status=OrderStatus.APPROVED.value,
            )
            session.add(su_order)
            await session.commit()

            # Generate session cookie
            token = generate_customer_session_token(customer.id)
            self.client.cookies.set(CUSTOMER_COOKIE_NAME, token)

            # 1. GET /my-account
            resp = self.client.get("/my-account")
            self.assertEqual(resp.status_code, 200)
            self.assertIn("حساب کاربری من", resp.text)
            self.assertIn("تستر حساب کاربری", resp.text)
            self.assertIn("زیرمجموعه‌ها و بازاریابی", resp.text)
            self.assertIn("زیرمجموعه خریدار", resp.text)

            # 2. POST /api/customer/convert-points
            conv_resp = self.client.post("/api/customer/convert-points", json={})
            self.assertEqual(conv_resp.status_code, 200)
            conv_data = conv_resp.json()
            self.assertTrue(conv_data["success"])
            self.assertEqual(conv_data["converted_points"], 10)
            self.assertEqual(conv_data["new_loyalty_points"], 0)
            self.assertGreater(conv_data["new_wallet_balance_irr"], 10000)

            # 3. GET /api/auth/logout
            logout_resp = self.client.get("/api/auth/logout", follow_redirects=False)
            self.assertEqual(logout_resp.status_code, 302)
            self.assertEqual(logout_resp.headers.get("location"), "/")


if __name__ == "__main__":
    unittest.main()
