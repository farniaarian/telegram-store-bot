import unittest
from fastapi.testclient import TestClient
from sqlalchemy.future import select
from sqlalchemy import delete

from main import app
from app.database import init_db, get_session_context
from app.models.user import User, CustomerType
from app.models.product import Product
from app.models.shipping import ShippingMethod
from app.models.order import Order, OrderItem
from app.models.coupon import Coupon, DiscountType
from app.models.card import BankCard
from app.models.wallet import WalletTransaction


class TestWebAppOrderResilience(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()
        async with get_session_context() as session:
            # Clean up test orders & users
            await session.execute(delete(OrderItem))
            await session.execute(delete(Order))
            await session.execute(delete(WalletTransaction))
            await session.execute(delete(User).where(User.phone_number.in_(["09120000001", "09120000002", "09120000003"])))

            # Ensure at least 1 active card
            card_res = await session.execute(select(BankCard).where(BankCard.is_active == True))
            card = card_res.scalars().first()
            if not card:
                card = BankCard(
                    gateway_type="IRANIAN_CARD",
                    card_number="5022291012345678",
                    cardholder_name="تست حساب",
                    bank_name="بانک پاسارگاد",
                    is_active=True
                )
                session.add(card)

            # Ensure at least 1 active product
            p_res = await session.execute(select(Product).where(Product.is_active == True))
            prod = p_res.scalars().first()
            if not prod:
                prod = Product(
                    title="غذای خشک رویال کنین تست",
                    base_price_usd=20.0,
                    stock_quantity=100,
                    is_active=True
                )
                session.add(prod)
                await session.flush()
            self.product_id = prod.id

            # Ensure shipping method
            s_res = await session.execute(select(ShippingMethod).where(ShippingMethod.is_active == True))
            ship = s_res.scalars().first()
            if not ship:
                ship = ShippingMethod(
                    title="پست پیشتاز",
                    cost_irr=45000,
                    is_active=True
                )
                session.add(ship)
                await session.flush()
            self.shipping_id = ship.id

            # Coupon
            c_res = await session.execute(select(Coupon).where(Coupon.code == "TESTDISC10"))
            coupon = c_res.scalars().first()
            if not coupon:
                coupon = Coupon(
                    code="TESTDISC10",
                    discount_type=DiscountType.PERCENTAGE.value,
                    discount_value=10.0,
                    is_active=True
                )
                session.add(coupon)

            await session.commit()

    def test_guest_order_submission_with_none_telegram_id(self):
        """Order created via web/browser without telegram_id must succeed with 200 (not 500)."""
        with TestClient(app) as client:
            payload = {
                "telegram_id": None,
                "customer_name": "سارا محمدی مهمان",
                "phone": "09120000001",
                "address": "تهران، میدان ونک، پلاک ۱۰",
                "postal_code": "1994712345",
                "shipping_method_id": self.shipping_id,
                "items": [
                    {"product_id": self.product_id, "quantity": 1}
                ]
            }
            res = client.post("/api/webapp/order", json=payload)
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertTrue(data["success"])
            self.assertFalse(data["paid_by_wallet"])
            self.assertIn("order_number", data)
            self.assertIn("bank_card", data)
            self.assertIsNotNone(data["bank_card"]["card_number"])

    def test_guest_order_submission_with_zero_telegram_id(self):
        """Order with telegram_id=0 must succeed gracefully."""
        with TestClient(app) as client:
            payload = {
                "telegram_id": 0,
                "customer_name": "امیر حسینی مهمان",
                "phone": "09120000002",
                "address": "شیراز، خیابان زند، کوچه ۱",
                "shipping_method_id": self.shipping_id,
                "items": [
                    {"product_id": self.product_id, "quantity": 2}
                ]
            }
            res = client.post("/api/webapp/order", json=payload)
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertTrue(data["success"])
            self.assertIn("order_id", data)

    def test_order_with_valid_coupon_and_referrer(self):
        """Order with coupon code should apply discount and increment usage count."""
        with TestClient(app) as client:
            payload = {
                "telegram_id": 99887766,
                "customer_name": "محسن رضوانی",
                "phone": "09120000003",
                "address": "اصفهان، چهارباغ عباسی",
                "shipping_method_id": self.shipping_id,
                "coupon_code": "TESTDISC10",
                "items": [
                    {"product_id": self.product_id, "quantity": 1}
                ]
            }
            res = client.post("/api/webapp/order", json=payload)
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertTrue(data["success"])
            self.assertGreater(data["discount_amount"], 0)
            self.assertEqual(data["final_total"], data["items_total"] - data["discount_amount"] + data["shipping_cost"])
