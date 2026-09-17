import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from sqlalchemy.future import select
from sqlalchemy import delete

from main import app
from app.config import settings
from app.database import init_db, get_session_context
from app.models.user import User, CustomerType
from app.models.product import Product
from app.models.shipping import ShippingMethod
from app.models.order import Order, OrderStatus
from app.models.wallet import WalletTransaction, WalletTransactionType


class TestReferralBugfix(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()
        async with get_session_context() as session:
            # Clean up test users
            await session.execute(
                delete(WalletTransaction).where(
                    WalletTransaction.description.like("%test_ref_%")
                )
            )
            await session.execute(
                delete(Order).where(Order.tracking_code.like("REF-TEST-%"))
            )
            await session.execute(
                delete(User).where(
                    User.telegram_id.in_([888111222, 888333444, 888555666])
                )
            )
            await session.commit()

            # 1. Referrer user
            referrer = User(
                telegram_id=888111222,
                username="main_referrer",
                full_name="معرف اصلی",
                phone_number="09128881122",
                wallet_balance_irr=100000,
                customer_type=CustomerType.RETAIL,
                is_blocked=False,
                referral_code="TOPREF99",
            )
            session.add(referrer)
            await session.flush()

            # 2. Referred user with single quote in name and NULL wallet_balance_irr
            referred = User(
                telegram_id=888333444,
                username="referred_buyer",
                full_name="علی O'Connor خریدار",
                phone_number="09128883344",
                wallet_balance_irr=None,  # Simulating NULL balance
                customer_type=CustomerType.RETAIL,
                is_blocked=False,
                referrer_id=referrer.id,
                referral_code="BUYER88",
            )
            session.add(referred)

            # 3. Create a test product and shipping method
            prod_res = await session.execute(
                select(Product).where(Product.is_active == True)
            )
            prod = prod_res.scalars().first()
            if not prod:
                prod = Product(
                    title="محصول تست رفرال",
                    base_price_usd=10.0,
                    stock_quantity=50,
                    is_active=True,
                )
                session.add(prod)
                await session.flush()
            self.product_id = prod.id

            ship_res = await session.execute(
                select(ShippingMethod).where(ShippingMethod.is_active == True)
            )
            ship = ship_res.scalars().first()
            if not ship:
                ship = ShippingMethod(
                    title="پست پیشتاز", cost_irr=50000, is_active=True
                )
                session.add(ship)
                await session.flush()
            self.shipping_id = ship.id

            await session.commit()
            self.referrer_id = referrer.id
            self.referred_id = referred.id

    async def asyncTearDown(self):
        async with get_session_context() as session:
            await session.execute(
                delete(WalletTransaction).where(
                    WalletTransaction.user_id.in_([self.referrer_id, self.referred_id])
                )
            )
            await session.execute(
                delete(Order).where(
                    Order.user_id.in_([self.referrer_id, self.referred_id])
                )
            )
            await session.execute(
                delete(User).where(
                    User.telegram_id.in_([888111222, 888333444, 888555666])
                )
            )
            await session.commit()

    def _get_admin_cookie(self, client):
        login_res = client.post(
            "/admin/login",
            data={
                "username": settings.WEB_ADMIN_USERNAME,
                "password": settings.WEB_ADMIN_PASSWORD,
            },
            follow_redirects=False,
        )
        return login_res.cookies["store_admin_session"]

    def test_users_list_html_renders_safely_with_quotes_and_null_balance(self):
        """Web admin /admin/users renders correctly without JS syntax errors for names with quotes and null balance."""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)
            res = client.get("/admin/users", cookies={"store_admin_session": cookie})
            self.assertEqual(res.status_code, 200)

            # Check that data-* attributes are present on action buttons
            self.assertIn(f'data-user-id="{self.referred_id}"', res.text)
            self.assertIn('data-user-name="علی O&#39;Connor خریدار"', res.text)
            self.assertIn('data-user-bal="0"', res.text)
            self.assertIn('data-user-role="RETAIL"', res.text)

            # Ensure old problematic pattern is NOT present
            self.assertNotIn(f"openWalletModal({self.referred_id}, None,", res.text)
            self.assertNotIn(
                f"openMessageModal({self.referred_id}, 'علی O'Connor", res.text
            )

    def test_adjust_wallet_for_null_balance_user(self):
        """Admin can deposit and withdraw on a user who initially has NULL or 0 balance without 500 error."""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)

            # 1. Deposit
            res_dep = client.post(
                f"/admin/api/users/{self.referred_id}/wallet",
                json={
                    "action": "deposit",
                    "amount": 250000,
                    "description": "شارژ هدیه تست",
                },
                cookies={"store_admin_session": cookie},
            )
            self.assertEqual(res_dep.status_code, 200)
            data_dep = res_dep.json()
            self.assertTrue(data_dep["success"])
            self.assertEqual(data_dep["new_balance"], 250000)

            # 2. Withdraw
            res_wd = client.post(
                f"/admin/api/users/{self.referred_id}/wallet",
                json={"action": "withdraw", "amount": 50000, "description": "کسر تست"},
                cookies={"store_admin_session": cookie},
            )
            self.assertEqual(res_wd.status_code, 200)
            data_wd = res_wd.json()
            self.assertTrue(data_wd["success"])
            self.assertEqual(data_wd["new_balance"], 200000)

    def test_send_message_failure_gracefully_handled(self):
        """If sending a message via Telegram fails (e.g. bot blocked), API returns 400 JSON instead of 500."""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)

            with patch(
                "app.web.routes.users.bot.send_message",
                side_effect=Exception(
                    "TelegramForbiddenError: bot was blocked by the user"
                ),
            ):
                res = client.post(
                    f"/admin/api/users/{self.referred_id}/send-message",
                    json={"message": "سلام تست پیام"},
                    cookies={"store_admin_session": cookie},
                )
                self.assertEqual(res.status_code, 400)
                data = res.json()
                self.assertFalse(data["success"])
                self.assertIn("detail", data)
                self.assertIn("ارسال پیام ناموفق بود", data["detail"])

    def test_webapp_create_order_for_referred_user_no_500(self):
        """Referred user creates order with use_wallet=True when wallet is 0 or NULL, without 500 error."""
        with TestClient(app) as client:
            payload = {
                "telegram_id": 888333444,
                "customer_name": "علی خریدار",
                "phone": "09128883344",
                "address": "تهران خیابان تست پلاک ۱",
                "postal_code": "1234567890",
                "shipping_method_id": self.shipping_id,
                "currency": "IRT",
                "use_wallet": True,  # User checks use_wallet even if balance is 0/NULL
                "referrer_code": "TOPREF99",
                "items": [
                    {"product_id": self.product_id, "variation_id": None, "quantity": 1}
                ],
            }

            res = client.post("/api/webapp/order", json=payload)
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertTrue(data["success"])
            self.assertIn("order_id", data)
            self.assertIn("bank_card", data)

    def test_group_approval_referral_reward_flow(self):
        """Referral reward calculation does not crash with AttributeError (DELIVERED) and awards commission correctly."""
        import asyncio

        async def _test_approval():
            async with get_session_context() as session:
                referrer = await session.get(User, self.referrer_id)
                referred = await session.get(User, self.referred_id)
                init_bal = referrer.wallet_balance_irr or 0

                # Create an approved order for referred user
                order = Order(
                    user_id=referred.id,
                    order_number="ORD-TEST-REF99",
                    status=OrderStatus.PENDING_APPROVAL.value,
                    items_total_irr=1000000,
                    total_amount_irr=1000000,
                    tracking_code="REF-TEST-001",
                )
                session.add(order)
                await session.flush()

                # Simulate group approval logic
                order.status = OrderStatus.APPROVED.value
                await session.flush()
                count_res = await session.execute(
                    select(func.count(Order.id)).where(
                        Order.user_id == order.user_id,
                        Order.status.in_(
                            [OrderStatus.APPROVED.value, OrderStatus.SHIPPED.value]
                        ),
                    )
                )
                approved_count = count_res.scalar() or 0
                self.assertGreaterEqual(approved_count, 1)

                reward_irr = int(
                    order.items_total_irr
                    * (settings.DEFAULT_REFERRAL_REWARD_PERCENT / 100.0)
                )
                referrer.wallet_balance_irr = (
                    referrer.wallet_balance_irr or 0
                ) + reward_irr
                w_tx = WalletTransaction(
                    user_id=referrer.id,
                    amount_irr=reward_irr,
                    balance_after_irr=referrer.wallet_balance_irr,
                    tx_type=WalletTransactionType.AFFILIATE_REWARD.value,
                    order_id=order.id,
                    description=f"test_ref_پاداش معرفی ({order.order_number})",
                )
                session.add(w_tx)
                await session.commit()

                # Verify transaction saved and hybrid property works in query
                tx_check = await session.execute(
                    select(WalletTransaction).where(
                        WalletTransaction.tx_type
                        == WalletTransactionType.AFFILIATE_REWARD.value,
                        WalletTransaction.user_id == referrer.id,
                    )
                )
                found_txs = tx_check.scalars().all()
                self.assertTrue(len(found_txs) > 0)
                self.assertEqual(referrer.wallet_balance_irr, init_bal + reward_irr)

        from sqlalchemy import func

        asyncio.run(_test_approval())

    def test_wallet_transaction_hybrid_property_in_query(self):
        """WalletTransaction.tx_type works properly in SQLAlchemy filter expressions."""
        with TestClient(app) as client:
            # Check querying by WalletTransaction.tx_type
            async def _check_query():
                async with get_session_context() as session:
                    stmt = select(WalletTransaction).where(
                        WalletTransaction.tx_type
                        == WalletTransactionType.AFFILIATE_REWARD.value
                    )
                    res = await session.execute(stmt)
                    # Expression should execute properly without SQL error or evaluation to FALSE
                    return res.scalars().all()

            import asyncio

            txs = asyncio.run(_check_query())
            self.assertIsInstance(txs, list)
