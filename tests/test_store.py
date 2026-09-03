import asyncio
import os
import unittest
from datetime import datetime

# Set test environment
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///./data/test_store.db"
os.environ["BOT_TOKEN"] = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz1234567"

from app.database import init_db, get_session_context, engine, Base
from app.models.product import Category, Product
from app.models.card import BankCard
from app.models.order import Order, OrderItem, OrderStatus
from app.models.user import User
from app.services.currency import compute_toman_price, fetch_live_usd_rate, update_all_product_prices
from app.services.round_robin import get_next_bank_card
from app.services.inventory import deduct_order_inventory, check_cart_stock

from sqlalchemy.future import select
from app.services.backup import create_database_backup

class TestStoreBotSystem(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        # Initialize DB
        await init_db()

    async def asyncTearDown(self):
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)

    def test_price_formula(self):
        """Test formula: ((usd_price * rate) * (1 + margin/100)) + fee rounded to 1000"""
        # E.g. $10 * 90,000 = 900,000. With 10% margin = 990,000. + 10,000 fee = 1,000,000.
        price = compute_toman_price(
            usd_price=10.0,
            dollar_rate=90000.0,
            margin_percent=10.0,
            fixed_fee=10000.0,
            rounding_unit=1000
        )
        self.assertEqual(price, 1000000)

        # Non-round fee: $15.5 * 93,250 * 1.15 + 20,000
        calc = compute_toman_price(
            usd_price=15.5,
            dollar_rate=93250.0,
            margin_percent=15.0,
            fixed_fee=20000.0,
            rounding_unit=1000
        )
        self.assertTrue(calc % 1000 == 0)
        self.assertGreater(calc, 1600000)

    async def test_round_robin_card_rotation(self):
        """Test that Round-Robin cycles evenly among active cards"""
        async with get_session_context() as session:
            c1 = BankCard(bank_name="ملی", cardholder_name="علی", card_number="6037991111111111", is_active=True, usage_count=0)
            c2 = BankCard(bank_name="ملت", cardholder_name="رضا", card_number="6104332222222222", is_active=True, usage_count=0)
            c3 = BankCard(bank_name="سامان", cardholder_name="سارا", card_number="6219863333333333", is_active=False, usage_count=0) # Inactive
            session.add_all([c1, c2, c3])
            await session.commit()

        # Selection 1
        async with get_session_context() as session:
            selected1 = await get_next_bank_card(session)
            self.assertEqual(selected1.usage_count, 1)
            card1_id = selected1.id

        # Selection 2 should pick the other active card (usage_count == 0)
        async with get_session_context() as session:
            selected2 = await get_next_bank_card(session)
            self.assertEqual(selected2.usage_count, 1)
            self.assertNotEqual(selected2.id, card1_id)

        # Selection 3: both active have usage_count 1, so either is picked and incremented to 2
        async with get_session_context() as session:
            selected3 = await get_next_bank_card(session)
            self.assertEqual(selected3.usage_count, 2)

    async def test_inventory_and_order_deduction(self):
        """Test stock validation and deduction on order approval"""
        async with get_session_context() as session:
            user = User(telegram_id=123456789, full_name="تستر")
            p1 = Product(title="کالای تست", base_price_usd=10.0, current_price_irr=1000000, stock_quantity=5, low_stock_threshold=2)
            session.add_all([user, p1])
            await session.commit()
            await session.refresh(p1)
            await session.refresh(user)

            p1_id = p1.id
            u_id = user.id

            # Check stock
            valid, _ = await check_cart_stock(session, [(p1_id, 3)])
            self.assertTrue(valid)

            invalid, err = await check_cart_stock(session, [(p1_id, 10)])
            self.assertFalse(invalid)
            self.assertIn("کافی نیست", err)

            # Create order
            order = Order(
                order_number="ORD-TEST-1",
                user_id=u_id,
                total_amount_irr=3000000,
                status=OrderStatus.PENDING_APPROVAL.value
            )
            session.add(order)
            await session.flush()

            item = OrderItem(
                order_id=order.id,
                product_id=p1_id,
                product_title="کالای تست",
                quantity=4,
                unit_price_irr=1000000,
                total_price_irr=4000000
            )
            session.add(item)
            await session.commit()
            order_id = order.id

        # Deduct inventory
        async with get_session_context() as session:
            low_stock_prods = await deduct_order_inventory(session, order_id)
            self.assertEqual(len(low_stock_prods), 1) # stock drops from 5 to 1, which is <= 2
            self.assertEqual(low_stock_prods[0].stock_quantity, 1)

    async def test_brand_and_tag_filtering(self):
        """Test products filtering by brand and tag"""
        async with get_session_context() as session:
            p1 = Product(title="گلکسی S24", brand="سامسونگ", tags="گیمینگ, پرفروش", current_price_irr=50000000)
            p2 = Product(title="گلکسی A54", brand="سامسونگ", tags="اقتصادی, پرفروش", current_price_irr=18000000)
            p3 = Product(title="آیفون 15", brand="اپل", tags="پرچمدار, لوکس", current_price_irr=70000000)
            session.add_all([p1, p2, p3])
            await session.commit()

        # Query by brand
        async with get_session_context() as session:
            samsung_res = await session.execute(select(Product).where(Product.brand == "سامسونگ"))
            samsung_prods = samsung_res.scalars().all()
            self.assertEqual(len(samsung_prods), 2)

            apple_res = await session.execute(select(Product).where(Product.brand == "اپل"))
            apple_prods = apple_res.scalars().all()
            self.assertEqual(len(apple_prods), 1)

            # Query by tag
            best_seller_res = await session.execute(select(Product).where(Product.tags.like("%پرفروش%")))
            best_sellers = best_seller_res.scalars().all()
            self.assertEqual(len(best_sellers), 2)

            gaming_res = await session.execute(select(Product).where(Product.tags.like("%گیمینگ%")))
            gaming_prods = gaming_res.scalars().all()
            self.assertEqual(len(gaming_prods), 1)

    async def test_group_member_shipment(self):
        """Test group member fulfillment of active order"""
        async with get_session_context() as session:
            user = User(telegram_id=987654321, full_name="خریدار تست")
            session.add(user)
            await session.flush()

            order = Order(
                order_number="ORD-SHIP-TEST",
                user_id=user.id,
                total_amount_irr=1000000,
                status=OrderStatus.APPROVED.value,
                shipping_full_name="خریدار تست",
                shipping_phone="09123456789",
                shipping_address="تهران، خیابان آزادی"
            )
            session.add(order)
            await session.commit()
            order_id = order.id

        # Member marks shipped
        async with get_session_context() as session:
            order = await session.get(Order, order_id)
            order.status = OrderStatus.SHIPPED.value
            order.shipped_by = "علی (پرسنل ارسال)"
            order.shipped_at = datetime.utcnow()
            await session.commit()

        async with get_session_context() as session:
            updated = await session.get(Order, order_id)
            self.assertEqual(updated.status, OrderStatus.SHIPPED.value)
            self.assertEqual(updated.shipped_by, "علی (پرسنل ارسال)")

    async def test_database_backup_creation(self):
        """Test safe SQLite database backup generation"""
        backup_file = await create_database_backup()
        self.assertIsNotNone(backup_file)
        self.assertTrue(backup_file.exists())
        self.assertTrue(backup_file.name.endswith(".sqlite.gz"))
        self.assertGreater(backup_file.stat().st_size, 0)
        # Clean up
        if backup_file.exists():
            backup_file.unlink()

if __name__ == "__main__":
    unittest.main()
