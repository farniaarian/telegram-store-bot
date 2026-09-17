import unittest
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.future import select

from main import app
from app.config import settings
from app.database import init_db, get_session_context
from app.models.user import User, CustomerType
from app.models.order import Order, OrderStatus
from app.models.wallet import WalletTransaction
from app.models.setting import AppSetting
from app.web.auth import get_current_webapp_user
from app.services.gamification import (
    get_loyalty_config,
    set_loyalty_config,
    award_loyalty_points,
)


class TestLoyaltyManagement(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()
        async with get_session_context() as session:
            # Clean test users and settings
            await session.execute(
                delete(User).where(User.telegram_id.in_([888111001, 888111002]))
            )
            await session.execute(
                delete(AppSetting).where(
                    AppSetting.key.in_(
                        [
                            "loyalty_enabled",
                            "loyalty_spend_per_point",
                            "loyalty_point_value_irr",
                            "loyalty_referral_bonus_points",
                            "loyalty_min_redeem_points",
                        ]
                    )
                )
            )
            await session.commit()

            # Create test referrer and customer
            u_referrer = User(
                telegram_id=888111001,
                username="loyalty_referrer",
                full_name="معرف وفادار",
                phone_number="09128881001",
                wallet_balance_irr=50000,
                loyalty_points=10,
                customer_type=CustomerType.RETAIL,
                referral_code="LOYALREF1",
            )
            session.add(u_referrer)
            await session.flush()

            u_customer = User(
                telegram_id=888111002,
                username="loyalty_buyer",
                full_name="خریدار باوفا",
                phone_number="09128881002",
                wallet_balance_irr=10000,
                loyalty_points=35,
                customer_type=CustomerType.RETAIL,
                referrer_id=u_referrer.id,
                referral_code="LOYALREF2",
            )
            session.add(u_customer)
            await session.commit()

            self.referrer_id = u_referrer.id
            self.customer_id = u_customer.id

    async def asyncTearDown(self):
        app.dependency_overrides.clear()
        async with get_session_context() as session:
            await session.execute(
                delete(WalletTransaction).where(
                    WalletTransaction.user_id.in_([self.referrer_id, self.customer_id])
                )
            )
            await session.execute(
                delete(Order).where(
                    Order.user_id.in_([self.referrer_id, self.customer_id])
                )
            )
            await session.execute(
                delete(User).where(User.telegram_id.in_([888111001, 888111002]))
            )
            await session.execute(
                delete(AppSetting).where(
                    AppSetting.key.in_(
                        [
                            "loyalty_enabled",
                            "loyalty_spend_per_point",
                            "loyalty_point_value_irr",
                            "loyalty_referral_bonus_points",
                            "loyalty_min_redeem_points",
                        ]
                    )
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
        return login_res.cookies.get("store_admin_session")

    async def test_get_and_set_loyalty_config(self):
        """Test reading defaults and saving custom loyalty settings in AppSetting"""
        async with get_session_context() as session:
            # Default config
            conf = await get_loyalty_config(session)
            self.assertTrue(conf["enabled"])
            self.assertEqual(conf["spend_per_point_irr"], 100000)
            self.assertEqual(conf["point_value_irr"], 1000)
            self.assertEqual(conf["referral_bonus_points"], 5)
            self.assertEqual(conf["min_redeem_points"], 1)

            # Update config
            await set_loyalty_config(
                session,
                enabled=False,
                spend_per_point_irr=50000,
                point_value_irr=2000,
                referral_bonus_points=50,
                min_redeem_points=25,
            )

            # Retrieve updated config
            updated = await get_loyalty_config(session)
            self.assertFalse(updated["enabled"])
            self.assertEqual(updated["spend_per_point_irr"], 50000)
            self.assertEqual(updated["point_value_irr"], 2000)
            self.assertEqual(updated["referral_bonus_points"], 50)
            self.assertEqual(updated["min_redeem_points"], 25)

    async def test_award_loyalty_points_dynamic_calculation(self):
        """Test dynamic calculation of loyalty points upon order completion"""
        async with get_session_context() as session:
            # Set spend per point to 25,000 and referral bonus to 15
            await set_loyalty_config(
                session,
                enabled=True,
                spend_per_point_irr=25000,
                point_value_irr=1000,
                referral_bonus_points=15,
                min_redeem_points=10,
            )

            # Create an approved order with 100,000 Tomans
            order = Order(
                order_number="ORD-LOYAL-1",
                user_id=self.customer_id,
                total_amount_irr=100000,
                status=OrderStatus.APPROVED.value,
            )
            session.add(order)
            await session.commit()
            await session.refresh(order)

            # Award points: 100,000 / 25,000 = 4 points for buyer, +15 for referrer
            earned = await award_loyalty_points(session, order)
            self.assertEqual(earned, 4)

            # Check customer points: initial 35 + 4 = 39
            res_c = await session.execute(
                select(User).where(User.id == self.customer_id)
            )
            c = res_c.scalar_one()
            self.assertEqual(c.loyalty_points, 39)

            # Check referrer points: initial 10 + 15 = 25
            res_r = await session.execute(
                select(User).where(User.id == self.referrer_id)
            )
            r = res_r.scalar_one()
            self.assertEqual(r.loyalty_points, 25)

    async def test_award_loyalty_points_when_disabled(self):
        """When loyalty feature is disabled, 0 points should be awarded"""
        async with get_session_context() as session:
            await set_loyalty_config(
                session,
                enabled=False,
                spend_per_point_irr=50000,
                point_value_irr=1000,
                referral_bonus_points=20,
                min_redeem_points=10,
            )

            order = Order(
                order_number="ORD-LOYAL-2",
                user_id=self.customer_id,
                total_amount_irr=200000,
                status=OrderStatus.APPROVED.value,
            )
            session.add(order)
            await session.commit()
            await session.refresh(order)

            earned = await award_loyalty_points(session, order)
            self.assertEqual(earned, 0)

            # Customer points must remain 35
            res_c = await session.execute(
                select(User).where(User.id == self.customer_id)
            )
            c = res_c.scalar_one()
            self.assertEqual(c.loyalty_points, 35)

    def test_admin_settings_save_loyalty(self):
        """Admin can submit POST /admin/settings/loyalty to update rules"""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)
            res = client.post(
                "/admin/settings/loyalty",
                cookies={"store_admin_session": cookie},
                data={
                    "loyalty_enabled": "true",
                    "spend_per_point_irr": "60000",
                    "point_value_irr": "1500",
                    "referral_bonus_points": "30",
                    "min_redeem_points": "15",
                },
                follow_redirects=False,
            )
            self.assertIn(res.status_code, [302, 303])
            self.assertIn("/admin/settings", res.headers["location"])

    def test_admin_adjust_points_add_and_deduct(self):
        """Admin can manually add and deduct points with bounds checking"""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)

            with patch(
                "app.web.routes.users.bot.send_message", new_callable=AsyncMock
            ) as mock_send:
                # 1. Add 20 points
                res_add = client.post(
                    f"/admin/api/users/{self.customer_id}/adjust-points",
                    cookies={"store_admin_session": cookie},
                    json={
                        "action": "add",
                        "points": 20,
                        "description": "پاداش مشارکت",
                        "notify_user": True,
                    },
                )
                self.assertEqual(res_add.status_code, 200)
                data_add = res_add.json()
                self.assertTrue(data_add["success"])
                self.assertEqual(data_add["new_points"], 55)  # 35 + 20
                mock_send.assert_awaited()

                # 2. Deduct 15 points
                res_deduct = client.post(
                    f"/admin/api/users/{self.customer_id}/adjust-points",
                    cookies={"store_admin_session": cookie},
                    json={
                        "action": "deduct",
                        "points": 15,
                        "description": "کسر دستی",
                        "notify_user": False,
                    },
                )
                self.assertEqual(res_deduct.status_code, 200)
                data_deduct = res_deduct.json()
                self.assertEqual(data_deduct["new_points"], 40)  # 55 - 15

                # 3. Deduct more points than available (should return 400)
                res_over = client.post(
                    f"/admin/api/users/{self.customer_id}/adjust-points",
                    cookies={"store_admin_session": cookie},
                    json={
                        "action": "deduct",
                        "points": 100,
                        "description": "کسر غیرمجاز",
                    },
                )
                self.assertEqual(res_over.status_code, 400)
                self.assertIn("کمتر از تعداد کسر", res_over.json()["detail"])

    def test_admin_users_view_includes_loyalty(self):
        """Admin users list & detail APIs return loyalty points information"""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)

            # Details API
            res_details = client.get(
                f"/admin/api/users/{self.customer_id}",
                cookies={"store_admin_session": cookie},
            )
            self.assertEqual(res_details.status_code, 200)
            data = res_details.json()
            self.assertTrue(data["success"])
            self.assertEqual(data["user"]["loyalty_points"], 35)

            # Page render
            res_page = client.get(
                "/admin/users", cookies={"store_admin_session": cookie}
            )
            self.assertEqual(res_page.status_code, 200)
            self.assertIn("مجموع امتیازات وفاداری", res_page.text)
            self.assertIn("امتیاز وفاداری", res_page.text)
            self.assertIn(f"points-cell-{self.customer_id}", res_page.text)

    async def test_webapp_redeem_points_endpoint(self):
        """Webapp users can redeem loyalty points for wallet balance at dynamic rate"""
        app.dependency_overrides[get_current_webapp_user] = lambda: {"id": 888111002}

        # Set min_redeem_points to 10
        async with get_session_context() as session:
            await set_loyalty_config(
                session,
                enabled=True,
                spend_per_point_irr=50000,
                point_value_irr=1000,
                referral_bonus_points=10,
                min_redeem_points=10,
            )

        with TestClient(app) as client:
            # 1. Redeem 20 points (customer has 35 points, rate 1 point = 1,000 Tomans)
            res = client.post("/api/webapp/wallet/redeem-points", data={"points": 20})
            self.assertEqual(res.status_code, 200)
            data = res.json()
            self.assertEqual(data["status"], "success")
            self.assertEqual(data["remaining_points"], 15)  # 35 - 20
            self.assertEqual(data["added_balance"], 20000)  # 20 * 1,000
            self.assertEqual(data["new_balance"], 30000)  # 10,000 + 20,000

            # 2. Redeem below min points limit (e.g. 5 points when min is 10)
            res_min = client.post(
                "/api/webapp/wallet/redeem-points", data={"points": 5}
            )
            self.assertEqual(res_min.status_code, 400)
            self.assertIn("حداقل امتیاز مجاز", res_min.json()["detail"])

            # 3. Redeem more than remaining points
            res_exceed = client.post(
                "/api/webapp/wallet/redeem-points", data={"points": 50}
            )
            self.assertEqual(res_exceed.status_code, 400)
            self.assertIn("کافی نیست", res_exceed.json()["detail"])
