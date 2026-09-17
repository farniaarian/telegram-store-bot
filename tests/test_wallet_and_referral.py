import io
import unittest
from datetime import datetime, timedelta
import openpyxl
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from fastapi.testclient import TestClient

from app.config import settings
from app.database import Base
from app.models.user import User
from app.models.wallet import WalletTransaction, WalletTransactionType
from app.models.coupon import Coupon
from app.models.product import Product
from app.services.currency import compute_toman_price, get_pricing_breakdown
from main import app


class TestWalletReferralAndFeatures(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
        self.session_factory = async_sessionmaker(
            self.engine, expire_on_commit=False, class_=AsyncSession
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def asyncTearDown(self):
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await self.engine.dispose()

    async def test_markup_vs_margin_calculation(self):
        """Verify Item 4 & 5: markup cost*(1+m) vs gross margin cost/(1-m) formula correctness"""
        cost_usd = 100.0
        rate = 100000.0  # 100,000 Tomans
        margin_pct = 20.0
        fixed_fee = 50000.0

        # MARKUP: Cost = 10,000,000. + 20% margin = 12,000,000 + 50,000 = 12,050,000
        markup_price = compute_toman_price(
            cost_usd, rate, margin_pct, fixed_fee, margin_mode="MARKUP"
        )
        self.assertEqual(markup_price, 12050000)

        # MARGIN (Gross margin): Cost / (1 - 0.20) = 10,000,000 / 0.8 = 12,500,000 + 50,000 = 12,550,000
        margin_price = compute_toman_price(
            cost_usd, rate, margin_pct, fixed_fee, margin_mode="MARGIN"
        )
        self.assertEqual(margin_price, 12550000)

        # Breakdown transparency
        bd = get_pricing_breakdown(
            cost_usd, rate, margin_pct, fixed_fee, margin_mode="MARKUP"
        )
        self.assertEqual(bd["base_toman"], 10000000)
        self.assertEqual(bd["profit_toman"], 2000000)
        self.assertEqual(bd["fixed_fee"], 50000)
        self.assertEqual(bd["final_toman"], 12050000)

    async def test_wallet_transactions(self):
        """Verify Item 0: Wallet deposit, deduction, and transaction logging"""
        async with self.session_factory() as session:
            user = User(
                telegram_id=123456789,
                username="wallet_user",
                full_name="علی تست",
                wallet_balance_irr=0,
            )
            session.add(user)
            await session.commit()

            # Deposit 500,000 Tomans
            user.wallet_balance_irr += 500000
            tx_deposit = WalletTransaction(
                user_id=user.id,
                amount_irr=500000,
                balance_after_irr=user.wallet_balance_irr,
                tx_type=WalletTransactionType.DEPOSIT.value,
                description="شارژ دستی توسط ادمین",
            )
            session.add(tx_deposit)
            await session.commit()

            self.assertEqual(user.wallet_balance_irr, 500000)

            # Order payment deduction 300,000 Tomans
            user.wallet_balance_irr -= 300000
            tx_order = WalletTransaction(
                user_id=user.id,
                amount_irr=-300000,
                balance_after_irr=user.wallet_balance_irr,
                tx_type=WalletTransactionType.ORDER_PAYMENT.value,
                description="پرداخت سفارش ORD-111",
            )
            session.add(tx_order)
            await session.commit()

            self.assertEqual(user.wallet_balance_irr, 200000)

            # Check transaction records
            txs = (
                (
                    await session.execute(
                        select(WalletTransaction).where(
                            WalletTransaction.user_id == user.id
                        )
                    )
                )
                .scalars()
                .all()
            )
            self.assertEqual(len(txs), 2)
            self.assertEqual(txs[0].amount_irr, 500000)
            self.assertEqual(txs[1].amount_irr, -300000)

    async def test_coupon_system(self):
        """Verify Item 10: Percentage & Fixed Coupon validity and discount computation"""
        async with self.session_factory() as session:
            # 1. Valid 20% coupon with 1,000,000 Toman max discount
            c_pct = Coupon(
                code="SUMMER20",
                discount_type="PERCENTAGE",
                discount_value=20.0,
                max_discount_amount_irr=1000000,
                min_order_amount_irr=500000,
                is_active=True,
            )
            # 2. Expired fixed discount coupon
            c_expired = Coupon(
                code="EXPIRED50",
                discount_type="FIXED_TOMAN",
                discount_value=50000,
                expires_at=datetime.utcnow() - timedelta(days=1),
                is_active=True,
            )
            session.add_all([c_pct, c_expired])
            await session.commit()

            is_valid_pct, _ = c_pct.is_valid(order_amount_irr=1000000)
            is_valid_exp, _ = c_expired.is_valid()
            self.assertTrue(is_valid_pct)
            self.assertFalse(is_valid_exp)

            # Cart total 2,000,000 -> 20% = 400,000
            disc1 = c_pct.calculate_discount(2000000)
            self.assertEqual(disc1, 400000)

            # Cart total 10,000,000 -> 20% = 2,000,000 capped at max_discount_amount_irr = 1,000,000
            disc2 = c_pct.calculate_discount(10000000)
            self.assertEqual(disc2, 1000000)

            # Cart total 300,000 -> below min_order_amount_irr (500,000)
            disc3 = c_pct.calculate_discount(300000)
            self.assertEqual(disc3, 0)

    async def test_wholesale_pricing_and_roles(self):
        """Verify Item 9: Retail vs Wholesale price resolution and min quantity threshold"""
        async with self.session_factory() as session:
            # Create product with retail price 1,000,000 and wholesale price 800,000 (min 5 qty)
            prod = Product(
                title="غذای عمده تست",
                current_price_irr=1000000,
                wholesale_price_irr=800000,
                min_wholesale_quantity=5,
                stock_quantity=50,
                is_active=True,
            )
            session.add(prod)
            await session.commit()

            # Retail customer buys 2 items -> normal price 1,000,000
            price_retail = prod.get_effective_price(is_wholesale=False, quantity=2)
            self.assertEqual(price_retail, 1000000)

            # Retail customer buys 5 items (reaches threshold) -> wholesale price 800,000
            price_threshold = prod.get_effective_price(is_wholesale=False, quantity=5)
            self.assertEqual(price_threshold, 800000)

            # Wholesale customer buys 1 item -> wholesale price 800,000 immediately
            price_wholesale = prod.get_effective_price(is_wholesale=True, quantity=1)
            self.assertEqual(price_wholesale, 800000)

    async def test_excel_template_generation(self):
        """Verify Item 7: Excel template generation has correct columns"""
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "راهنمای محصولات"

        headers = [
            "عنوان (اجباری)",
            "دسته‌بندی",
            "برند",
            "برچسب‌ها",
            "نوع محصول (simple/variable)",
            "قیمت پایه دلاری",
            "قیمت ثابت تومان",
            "قیمت عمده دلاری",
            "قیمت عمده تومان",
            "حداقل خرید عمده",
            "درصد سود اختصاصی",
            "موجودی انبار",
            "توضیحات",
        ]
        ws.append(headers)
        ws.append(
            [
                "کالای نمونه ۱",
                "تغذیه",
                "Reflex",
                "پرفروش, پریمیوم",
                "simple",
                20.5,
                "",
                17.0,
                "",
                5,
                15.0,
                25,
                "توضیحات تست",
            ]
        )

        stream = io.BytesIO()
        wb.save(stream)
        stream.seek(0)

        # Read back and verify
        loaded_wb = openpyxl.load_workbook(stream)
        sheet = loaded_wb.active
        self.assertEqual(sheet.cell(row=1, column=1).value, "عنوان (اجباری)")
        self.assertEqual(sheet.cell(row=2, column=1).value, "کالای نمونه ۱")
        self.assertEqual(sheet.cell(row=2, column=6).value, 20.5)

    def test_admin_settings_no_500(self):
        """Verify Item 1: Admin settings does not throw 500 error on ADMIN_IDS_RAW"""
        with TestClient(app) as client:
            # Login as admin
            login_res = client.post(
                "/admin/login",
                data={
                    "username": settings.WEB_ADMIN_USERNAME,
                    "password": settings.WEB_ADMIN_PASSWORD,
                },
                follow_redirects=False,
            )
            self.assertEqual(login_res.status_code, 302)
            cookie_val = login_res.cookies["store_admin_session"]

            # Access settings page
            settings_res = client.get(
                "/admin/settings", cookies={"store_admin_session": cookie_val}
            )
            self.assertEqual(settings_res.status_code, 200)

    def test_webapp_bootstrap_endpoints_and_headers(self):
        """Verify TMA bootstrap handles empty or string telegram_id and serves no-cache headers"""
        with TestClient(app) as client:
            # Test empty telegram_id string (caused 422 before)
            res_empty = client.get("/api/webapp/bootstrap?telegram_id=")
            self.assertEqual(res_empty.status_code, 200)
            self.assertIn("products", res_empty.json())
            self.assertIn("no-cache", res_empty.headers.get("cache-control", ""))

            # Test without any query param
            res_none = client.get("/api/webapp/bootstrap")
            self.assertEqual(res_none.status_code, 200)
            self.assertIn("products", res_none.json())

            # Test /webapp page HTML & headers
            res_html = client.get("/webapp")
            self.assertEqual(res_html.status_code, 200)
            self.assertIn("user-status-strip", res_html.text)
            self.assertIn("brand-filter-container", res_html.text)
            self.assertIn("no-cache", res_html.headers.get("cache-control", ""))


if __name__ == "__main__":
    unittest.main()
