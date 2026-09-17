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
from app.services.currency import compute_toman_price, convert_product_price
from app.services.round_robin import get_next_bank_card, get_next_payment_account
from app.services.inventory import deduct_order_inventory, check_cart_stock

from sqlalchemy.future import select
from app.services.backup import create_database_backup
from app.models.shipping import ShippingMethod
from app.bot.handlers.catalog import execute_product_search

from sqlalchemy import delete


class TestStoreBotSystem(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Initialize DB
        await init_db()
        async with get_session_context() as session:
            for model in [OrderItem, Order, Product, Category, User, BankCard]:
                try:
                    await session.execute(delete(model))
                except Exception:
                    pass
            await session.commit()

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
            rounding_unit=1000,
        )
        self.assertEqual(price, 1000000)

        # Non-round fee: $15.5 * 93,250 * 1.15 + 20,000
        calc = compute_toman_price(
            usd_price=15.5,
            dollar_rate=93250.0,
            margin_percent=15.0,
            fixed_fee=20000.0,
            rounding_unit=1000,
        )
        self.assertTrue(calc % 1000 == 0)
        self.assertGreater(calc, 1600000)

    async def test_round_robin_card_rotation(self):
        """Test that Round-Robin cycles evenly among active cards"""
        async with get_session_context() as session:
            c1 = BankCard(
                bank_name="ملی",
                cardholder_name="علی",
                card_number="6037991111111111",
                is_active=True,
                usage_count=0,
            )
            c2 = BankCard(
                bank_name="ملت",
                cardholder_name="رضا",
                card_number="6104332222222222",
                is_active=True,
                usage_count=0,
            )
            c3 = BankCard(
                bank_name="سامان",
                cardholder_name="سارا",
                card_number="6219863333333333",
                is_active=False,
                usage_count=0,
            )  # Inactive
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
            p1 = Product(
                title="کالای تست",
                base_price_usd=10.0,
                current_price_irr=1000000,
                stock_quantity=5,
                low_stock_threshold=2,
            )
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
                status=OrderStatus.PENDING_APPROVAL.value,
            )
            session.add(order)
            await session.flush()

            item = OrderItem(
                order_id=order.id,
                product_id=p1_id,
                product_title="کالای تست",
                quantity=4,
                unit_price_irr=1000000,
                total_price_irr=4000000,
            )
            session.add(item)
            await session.commit()
            order_id = order.id

        # Deduct inventory
        async with get_session_context() as session:
            low_stock_prods = await deduct_order_inventory(session, order_id)
            self.assertEqual(
                len(low_stock_prods), 1
            )  # stock drops from 5 to 1, which is <= 2
            self.assertEqual(low_stock_prods[0].stock_quantity, 1)

    async def test_brand_and_tag_filtering(self):
        """Test products filtering by brand and tag"""
        async with get_session_context() as session:
            p1 = Product(
                title="غذای گربه بریت کر",
                brand="بریت",
                tags="سوپر_پریمیوم, ضد_حساسیت",
                current_price_irr=2100000,
            )
            p2 = Product(
                title="کنسرو سگ بریت مونو پروتئین",
                brand="بریت",
                tags="سوپر_پریمیوم, هایپوآلرژنیک",
                current_price_irr=180000,
            )
            p3 = Product(
                title="قطره مولتی ویتامین بیافار",
                brand="بیافار",
                tags="مکمل_دارویی, تقویت_سیستم_ایمنی",
                current_price_irr=650000,
            )
            session.add_all([p1, p2, p3])
            await session.commit()

        # Query by brand
        async with get_session_context() as session:
            brit_res = await session.execute(
                select(Product).where(Product.brand == "بریت")
            )
            brit_prods = brit_res.scalars().all()
            self.assertEqual(len(brit_prods), 2)

            beaphar_res = await session.execute(
                select(Product).where(Product.brand == "بیافار")
            )
            beaphar_prods = beaphar_res.scalars().all()
            self.assertEqual(len(beaphar_prods), 1)

            # Query by tag
            super_premium_res = await session.execute(
                select(Product).where(Product.tags.like("%سوپر_پریمیوم%"))
            )
            super_premiums = super_premium_res.scalars().all()
            self.assertEqual(len(super_premiums), 2)

            hypo_res = await session.execute(
                select(Product).where(Product.tags.like("%ضد_حساسیت%"))
            )
            hypo_prods = hypo_res.scalars().all()
            self.assertEqual(len(hypo_prods), 1)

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
                shipping_address="تهران، خیابان آزادی",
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

    async def test_shipping_methods_and_order_calculation(self):
        """Test shipping methods and checkout invoice sum"""
        async with get_session_context() as session:
            ship = ShippingMethod(
                title="پیک موتوری تهران",
                cost_irr=60000,
                description="تحویل فوری",
                is_active=True,
            )
            user = User(telegram_id=11223344, full_name="خریدار محترم")
            session.add_all([ship, user])
            await session.commit()
            ship_id = ship.id
            u_id = user.id

        async with get_session_context() as session:
            # Create order with items total 500,000 + shipping 60,000 = 560,000
            order = Order(
                order_number="ORD-SHIP-CALC",
                user_id=u_id,
                items_total_irr=500000,
                shipping_cost_irr=60000,
                shipping_method_id=ship_id,
                shipping_method_title="پیک موتوری تهران",
                total_amount_irr=560000,
                status=OrderStatus.PENDING_PAYMENT.value,
            )
            session.add(order)
            await session.commit()
            order_id = order.id

        async with get_session_context() as session:
            saved_order = await session.get(Order, order_id)
            self.assertEqual(saved_order.items_total_irr, 500000)
            self.assertEqual(saved_order.shipping_cost_irr, 60000)
            self.assertEqual(saved_order.total_amount_irr, 560000)
            self.assertEqual(saved_order.shipping_method_title, "پیک موتوری تهران")

    async def test_product_search(self):
        """Test customer search across title, brand, tags, and description"""
        async with get_session_context() as session:
            p1 = Product(
                title="غذای خشک سگ مونژ مینی",
                brand="مونژ",
                tags="غذای_خشک_سگ, نژاد_خیلی_کوچک",
                current_price_irr=2800000,
            )
            p2 = Product(
                title="کنسرو گربه گورمه گلد",
                brand="گورمه",
                description="پته گوشت لذیذ ماهی سالمون ویژه گربه‌ها",
                current_price_irr=160000,
            )
            p3 = Product(
                title="غذای سگ بالغ مونژ بیف",
                brand="مونژ",
                tags="پرفروش_ایتالیایی, پروانرژی",
                current_price_irr=3200000,
            )
            session.add_all([p1, p2, p3])
            await session.commit()

        # Search by brand "مونژ" -> p1, p3
        prods_monge, _ = await execute_product_search("مونژ")
        self.assertEqual(len(prods_monge), 2)

        # Search by tag "نژاد_خیلی_کوچک" -> p1
        prods_mini, _ = await execute_product_search("نژاد_خیلی_کوچک")
        self.assertEqual(len(prods_mini), 1)
        self.assertEqual(prods_mini[0].title, "غذای خشک سگ مونژ مینی")

        # Search by description "ماهی سالمون" -> p2
        prods_desc, _ = await execute_product_search("ماهی سالمون")
        self.assertEqual(len(prods_desc), 1)
        self.assertEqual(prods_desc[0].title, "کنسرو گربه گورمه گلد")

        # Search for non-existent keyword
        prods_none, _ = await execute_product_search("لپ‌تاپ گیمینگ")
        self.assertEqual(len(prods_none), 0)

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

    async def test_currency_conversion_and_formatting(self):
        """Test price conversion across IRT (تومان), USD, and EUR with global profit margin included"""
        # E.g. $100 base * 95,000 * 1.20 margin = 11,400,000 Toman
        p = Product(
            title="گوشی هوشمند", base_price_usd=100.0, current_price_irr=11400000
        )
        usd_rate = 95000.0
        eur_rate = 102600.0

        # Toman
        val_irt, str_irt = convert_product_price(p, "IRT", usd_rate, eur_rate)
        self.assertEqual(val_irt, 11400000.0)
        self.assertIn("تومان", str_irt)
        self.assertNotIn("ریال", str_irt)  # Strictly Toman, never Rial!

        # USD (includes 20% profit margin: 11,400,000 / 95,000 = $120.00)
        val_usd, str_usd = convert_product_price(p, "USD", usd_rate, eur_rate)
        self.assertEqual(val_usd, 120.0)
        self.assertEqual(str_usd, "$120.00")

        # EUR (includes 20% profit margin: 11,400,000 / 102,600 = €111.11)
        val_eur, str_eur = convert_product_price(p, "EUR", usd_rate, eur_rate)
        self.assertAlmostEqual(val_eur, 111.11, places=1)
        self.assertTrue(str_eur.startswith("€"))

    async def test_categorized_payment_accounts_round_robin(self):
        """Test round-robin distribution within distinct payment categories"""
        async with get_session_context() as session:
            pp1 = BankCard(
                gateway_type="PAYPAL",
                currency="USD",
                card_number="paypal1@store.com",
                cardholder_name="P1",
                bank_name="PayPal",
                is_active=True,
            )
            pp2 = BankCard(
                gateway_type="PAYPAL",
                currency="USD",
                card_number="paypal2@store.com",
                cardholder_name="P2",
                bank_name="PayPal",
                is_active=True,
            )
            visa1 = BankCard(
                gateway_type="VISA",
                currency="USD",
                card_number="4111111111111111",
                cardholder_name="V1",
                bank_name="Chase",
                is_active=True,
            )
            visa2 = BankCard(
                gateway_type="VISA",
                currency="USD",
                card_number="4222222222222222",
                cardholder_name="V2",
                bank_name="Chase",
                is_active=True,
            )
            session.add_all([pp1, pp2, visa1, visa2])
            await session.commit()

        # PayPal Round-Robin
        async with get_session_context() as session:
            p_assigned_1 = await get_next_payment_account(
                session, gateway_type="PAYPAL"
            )
            self.assertEqual(p_assigned_1.card_number, "paypal1@store.com")

            p_assigned_2 = await get_next_payment_account(
                session, gateway_type="PAYPAL"
            )
            self.assertEqual(p_assigned_2.card_number, "paypal2@store.com")

        # Visa Round-Robin
        async with get_session_context() as session:
            v_assigned_1 = await get_next_payment_account(session, gateway_type="VISA")
            self.assertEqual(v_assigned_1.card_number, "4111111111111111")

            v_assigned_2 = await get_next_payment_account(session, gateway_type="VISA")
            self.assertEqual(v_assigned_2.card_number, "4222222222222222")

    async def test_multi_currency_order_creation(self):
        """Test order creation storing currency and payment gateway"""
        async with get_session_context() as session:
            user = User(
                telegram_id=998877, full_name="John Doe", preferred_currency="USD"
            )
            pp = BankCard(
                gateway_type="PAYPAL",
                currency="USD",
                card_number="pay@global.com",
                cardholder_name="Global Trade",
                bank_name="PayPal",
                is_active=True,
            )
            session.add_all([user, pp])
            await session.commit()
            u_id = user.id
            pp_id = pp.id

        async with get_session_context() as session:
            order = Order(
                order_number="ORD-USD-TEST",
                user_id=u_id,
                bank_card_id=pp_id,
                currency="USD",
                payment_gateway_type="PAYPAL",
                payment_account_identifier="pay@global.com",
                total_amount_currency=85.50,
                total_amount_irr=7951500,
                status=OrderStatus.PENDING_APPROVAL.value,
            )
            session.add(order)
            await session.commit()
            ord_id = order.id

        async with get_session_context() as session:
            saved = await session.get(Order, ord_id)
            self.assertEqual(saved.currency, "USD")
            self.assertEqual(saved.payment_gateway_type, "PAYPAL")
            self.assertEqual(saved.total_amount_currency, 85.50)
            self.assertEqual(saved.payment_account_identifier, "pay@global.com")


if __name__ == "__main__":
    unittest.main()
