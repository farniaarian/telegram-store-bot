import os
import unittest
from fastapi.testclient import TestClient
from unittest.mock import patch, AsyncMock

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///./data/test_store.db"
os.environ["BOT_TOKEN"] = "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz1234567"

from main import app
from app.config import settings
from app.database import get_session_context
from app.models.user import User, CustomerType
from app.models.order import Order, OrderStatus, OrderItem
from app.models.product import Product
from sqlalchemy import delete


class TestOrdersAndBroadcastSystem(unittest.TestCase):
    def test_orders_filtering_editing_and_broadcast(self):
        with TestClient(app) as client:
            # 1. Login to admin panel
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
            cookies = {"store_admin_session": cookie_val}

            # 2. Setup test data in DB: Users & Orders
            import asyncio

            async def seed_data():
                async with get_session_context() as session:
                    # Clean up existing test data if left over
                    await session.execute(
                        delete(OrderItem).where(
                            OrderItem.product_title == "غذای تست انبار"
                        )
                    )
                    await session.execute(
                        delete(Order).where(Order.order_number.like("ORD-TEST-%"))
                    )
                    await session.execute(
                        delete(Product).where(Product.title == "غذای تست انبار")
                    )
                    await session.execute(
                        delete(User).where(User.telegram_id.in_([99887766, 88776655]))
                    )
                    await session.commit()

                    # Create test users
                    u1 = User(
                        telegram_id=99887766,
                        full_name="مشتری تست ۱",
                        username="test_user_1",
                        customer_type=CustomerType.RETAIL,
                        wallet_balance_irr=500000,
                    )
                    u2 = User(
                        telegram_id=88776655,
                        full_name="همکار تست ۲",
                        username="test_user_2",
                        customer_type=CustomerType.WHOLESALE,
                        wallet_balance_irr=0,
                    )
                    session.add_all([u1, u2])
                    await session.flush()

                    # Create product for stock deduction test
                    prod = Product(
                        title="غذای تست انبار",
                        product_type="simple",
                        stock_quantity=15,
                        current_price_irr=200000,
                    )
                    session.add(prod)
                    await session.flush()

                    # Create order in PENDING_PAYMENT
                    ord_pending = Order(
                        order_number="ORD-TEST-FILTER-01",
                        user_id=u1.id,
                        status=OrderStatus.PENDING_PAYMENT.value,
                        total_amount_irr=400000,
                        shipping_full_name="مشتری تست ۱",
                    )
                    session.add(ord_pending)
                    await session.flush()

                    it = OrderItem(
                        order_id=ord_pending.id,
                        product_id=prod.id,
                        product_title=prod.title,
                        quantity=2,
                        unit_price_irr=200000,
                        total_price_irr=400000,
                    )
                    session.add(it)
                    await session.commit()
                    return ord_pending.id, prod.id, u1.id, u2.id

            order_id, prod_id, u1_id, u2_id = asyncio.run(seed_data())

            # 3. Test Orders List with Filter
            res_all = client.get("/admin/orders", cookies=cookies)
            self.assertEqual(res_all.status_code, 200)
            self.assertIn("ORD-TEST-FILTER-01", res_all.text)
            self.assertIn("⏳ در انتظار پرداخت", res_all.text)

            res_filter_pending = client.get(
                "/admin/orders?status=PENDING_PAYMENT", cookies=cookies
            )
            self.assertEqual(res_filter_pending.status_code, 200)
            self.assertIn("ORD-TEST-FILTER-01", res_filter_pending.text)

            # 4. Test Manual Edit Order Status -> SHIPPED with Tracking Code
            with patch(
                "app.bot.bot_instance.bot.send_message", new_callable=AsyncMock
            ) as mock_send_msg:
                edit_res = client.post(
                    f"/admin/api/orders/{order_id}/edit",
                    json={
                        "status": "SHIPPED",
                        "tracking_code": "POST-TRACK-998877",
                        "admin_note": "ارسال با پست ویژه",
                        "notify_customer": True,
                    },
                    cookies=cookies,
                )
                self.assertEqual(edit_res.status_code, 200)
                edit_data = edit_res.json()
                self.assertTrue(edit_data.get("success"))
                self.assertEqual(edit_data["status"], "SHIPPED")
                self.assertEqual(edit_data["tracking_code"], "POST-TRACK-998877")
                self.assertTrue(mock_send_msg.called)

            # 5. Verify order in DB has tracking code and status SHIPPED
            async def check_order():
                async with get_session_context() as session:
                    res = await session.get(Order, order_id)
                    return res.status, res.tracking_code

            status_val, track_val = asyncio.run(check_order())
            self.assertEqual(status_val, OrderStatus.SHIPPED.value)
            self.assertEqual(track_val, "POST-TRACK-998877")

            # 6. Test Broadcast Audience Counts API
            bc_counts_res = client.get(
                "/admin/api/broadcast/audience-counts", cookies=cookies
            )
            self.assertEqual(bc_counts_res.status_code, 200)
            counts_data = bc_counts_res.json()
            self.assertTrue(counts_data.get("success"))
            self.assertIn("ALL", counts_data["counts"])
            self.assertGreaterEqual(counts_data["counts"]["ALL"], 2)
            self.assertGreaterEqual(counts_data["counts"]["HAS_WALLET"], 1)

            # 7. Test Users Search for Direct Message
            search_res = client.get(
                "/admin/api/broadcast/users-search?q=مشتری", cookies=cookies
            )
            self.assertEqual(search_res.status_code, 200)
            search_data = search_res.json()
            self.assertTrue(search_data.get("success"))
            self.assertGreaterEqual(len(search_data["users"]), 1)
            self.assertEqual(search_data["users"][0]["id"], u1_id)

            # 8. Test Broadcast Send API (to ALL)
            with patch(
                "app.bot.bot_instance.bot.send_message", new_callable=AsyncMock
            ) as mock_send_bc:
                send_res = client.post(
                    "/admin/api/broadcast/send",
                    data={
                        "target_type": "ALL",
                        "message_text": "<b>تخفیف ویژه آخر هفته!</b>\nکلیه محصولات با ۱۰٪ تخفیف ارائه می‌گردد.",
                        "button_text": "🛍️ ورود به فروشگاه",
                        "button_url": "https://t.me/your_bot",
                    },
                    cookies=cookies,
                )
                self.assertEqual(send_res.status_code, 200)
                send_data = send_res.json()
                self.assertTrue(send_data.get("success"))
                self.assertGreaterEqual(send_data["sent_count"], 1)
                self.assertTrue(mock_send_bc.called)

            # 9. Test Broadcast Page HTML Renders with History Log
            bc_page_res = client.get("/admin/broadcast", cookies=cookies)
            self.assertEqual(bc_page_res.status_code, 200)
            self.assertIn("مرکز ارسال پیام و اطلاع‌رسانی", bc_page_res.text)
            self.assertIn("تخفیف ویژه آخر هفته", bc_page_res.text)


if __name__ == "__main__":
    unittest.main()
