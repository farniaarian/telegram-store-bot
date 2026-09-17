import unittest
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient

from main import app
from app.config import settings
from app.database import init_db, get_session_context
from app.models.user import User, CustomerType
from app.models.wallet import WalletTransaction

from sqlalchemy import delete


class TestUsersAdminManagement(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()
        async with get_session_context() as session:
            await session.execute(
                delete(User).where(
                    User.telegram_id.in_([111222333, 444555666, 777888999])
                )
            )
            await session.commit()

        async with get_session_context() as session:
            # Create test users
            u1 = User(
                telegram_id=111222333,
                username="testbuyer",
                full_name="خریدار اول",
                phone_number="09121112233",
                wallet_balance_irr=150000,
                customer_type=CustomerType.RETAIL,
                is_blocked=False,
                referral_code="REF111",
            )
            u2 = User(
                telegram_id=444555666,
                username="wholesaler1",
                full_name="همکار عمده‌فروش",
                phone_number="09124445566",
                wallet_balance_irr=500000,
                customer_type=CustomerType.WHOLESALE,
                is_blocked=False,
                referral_code="REF222",
            )
            u3 = User(
                telegram_id=777888999,
                username="blockeduser",
                full_name="کاربر مسدود",
                phone_number="09127778899",
                wallet_balance_irr=0,
                customer_type=CustomerType.RETAIL,
                is_blocked=True,
                referral_code="REF333",
            )
            session.add_all([u1, u2, u3])
            await session.commit()
            self.user1_id = u1.id
            self.user2_id = u2.id
            self.user3_id = u3.id

    async def asyncTearDown(self):
        async with get_session_context() as session:
            await session.execute(
                delete(WalletTransaction).where(
                    WalletTransaction.user_id.in_(
                        [self.user1_id, self.user2_id, self.user3_id]
                    )
                )
            )
            await session.execute(
                delete(User).where(
                    User.telegram_id.in_([111222333, 444555666, 777888999])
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

    def test_users_list_requires_auth(self):
        """Accessing /admin/users without login redirects to /admin/login"""
        with TestClient(app) as client:
            res = client.get("/admin/users", follow_redirects=False)
            self.assertIn(res.status_code, [302, 303, 307])
            self.assertIn("/admin/login", res.headers["location"])

    def test_users_list_page_render(self):
        """Admin accesses /admin/users and sees user list and summary metrics"""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)
            res = client.get("/admin/users", cookies={"store_admin_session": cookie})
            self.assertEqual(res.status_code, 200)
            self.assertIn("مدیریت و جزئیات کاربران", res.text)
            self.assertIn("خریدار اول", res.text)
            self.assertIn("همکار عمده‌فروش", res.text)
            self.assertIn("کاربر مسدود", res.text)
            self.assertIn("testbuyer", res.text)

    def test_users_filtering(self):
        """Filter users by role and status"""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)

            # Filter by Wholesale role
            res_ws = client.get(
                "/admin/users?role=WHOLESALE", cookies={"store_admin_session": cookie}
            )
            self.assertEqual(res_ws.status_code, 200)
            self.assertIn("همکار عمده‌فروش", res_ws.text)
            self.assertNotIn("testbuyer", res_ws.text)

            # Filter by Blocked status
            res_blk = client.get(
                "/admin/users?status_filter=blocked",
                cookies={"store_admin_session": cookie},
            )
            self.assertEqual(res_blk.status_code, 200)
            self.assertIn("کاربر مسدود", res_blk.text)
            self.assertNotIn("wholesaler1", res_blk.text)

            # Search by telegram_id
            res_search = client.get(
                "/admin/users?q=111222333", cookies={"store_admin_session": cookie}
            )
            self.assertEqual(res_search.status_code, 200)
            self.assertIn("خریدار اول", res_search.text)
            self.assertNotIn("کاربر مسدود", res_search.text)

    def test_get_user_details_api(self):
        """API /admin/api/users/{id} returns full user profile and sub-collections"""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)
            res = client.get(
                f"/admin/api/users/{self.user1_id}",
                cookies={"store_admin_session": cookie},
            )
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertTrue(data["success"])
            self.assertEqual(data["user"]["telegram_id"], 111222333)
            self.assertEqual(data["user"]["wallet_balance_irr"], 150000)
            self.assertIn("orders", data)
            self.assertIn("wallet_transactions", data)
            self.assertIn("referrals", data)

    @patch("app.web.routes.users.bot.send_message", new_callable=AsyncMock)
    def test_adjust_wallet_deposit_and_withdraw(self, mock_send_msg):
        """Admin can deposit and withdraw funds to/from user's wallet with transaction logs"""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)

            # 1. Deposit 50,000 Tomans
            res_dep = client.post(
                f"/admin/api/users/{self.user1_id}/wallet",
                json={
                    "action": "deposit",
                    "amount": 50000,
                    "description": "پاداش وفاداری",
                },
                cookies={"store_admin_session": cookie},
            )
            self.assertEqual(res_dep.status_code, 200)
            self.assertEqual(res_dep.json()["new_balance"], 200000)  # 150,000 + 50,000

            # 2. Withdraw 30,000 Tomans
            res_wd = client.post(
                f"/admin/api/users/{self.user1_id}/wallet",
                json={
                    "action": "withdraw",
                    "amount": 30000,
                    "description": "کسر بابت استرداد",
                },
                cookies={"store_admin_session": cookie},
            )
            self.assertEqual(res_wd.status_code, 200)
            self.assertEqual(res_wd.json()["new_balance"], 170000)  # 200,000 - 30,000

            # 3. Withdraw exceeding balance fails with 400
            res_excess = client.post(
                f"/admin/api/users/{self.user1_id}/wallet",
                json={"action": "withdraw", "amount": 9999999},
                cookies={"store_admin_session": cookie},
            )
            self.assertEqual(res_excess.status_code, 400)

    @patch("app.web.routes.users.bot.send_message", new_callable=AsyncMock)
    def test_update_user_role(self, mock_send_msg):
        """Admin can promote retail customer to WHOLESALE role"""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)

            res = client.post(
                f"/admin/api/users/{self.user1_id}/role",
                json={"role": "WHOLESALE"},
                cookies={"store_admin_session": cookie},
            )
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["role"], "WHOLESALE")

    def test_toggle_user_block(self):
        """Admin can toggle blocked state of customer"""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)

            # Block user 1
            res1 = client.post(
                f"/admin/api/users/{self.user1_id}/toggle-block",
                cookies={"store_admin_session": cookie},
            )
            self.assertEqual(res1.status_code, 200)
            self.assertTrue(res1.json()["is_blocked"])

            # Unblock user 3
            res3 = client.post(
                f"/admin/api/users/{self.user3_id}/toggle-block",
                cookies={"store_admin_session": cookie},
            )
            self.assertEqual(res3.status_code, 200)
            self.assertFalse(res3.json()["is_blocked"])

    @patch("app.web.routes.users.bot.send_message", new_callable=AsyncMock)
    def test_send_direct_message(self, mock_send_msg):
        """Admin can send a direct telegram message to customer"""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)

            res = client.post(
                f"/admin/api/users/{self.user1_id}/send-message",
                json={"message": "سلام، سفارش شما بسته‌بندی شد."},
                cookies={"store_admin_session": cookie},
            )
            self.assertEqual(res.status_code, 200)
            self.assertTrue(res.json()["success"])
            mock_send_msg.assert_called_once()


if __name__ == "__main__":
    unittest.main()
