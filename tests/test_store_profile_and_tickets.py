import unittest
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from fastapi.testclient import TestClient

from app.database import Base, get_db
from app.models.user import User, CustomerType
from app.models.ticket import Ticket, TicketMessage, TicketStatus, TicketPriority
from app.web.routes.customer_auth import (
    generate_customer_session_token,
    CUSTOMER_COOKIE_NAME,
)
from main import app


class TestStoreProfileAndTickets(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
        self.session_factory = async_sessionmaker(
            self.engine, expire_on_commit=False, class_=AsyncSession
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async def override_get_db():
            async with self.session_factory() as session:
                yield session

        app.dependency_overrides[get_db] = override_get_db
        self.client = TestClient(app)

        # Create a test customer
        async with self.session_factory() as session:
            self.user = User(
                telegram_id=987654321,
                username="test_customer",
                full_name="مشتری اولیه",
                phone_number="09120000000",
                address="تهران، خیابان ولیعصر",
                postal_code="1234567890",
                customer_type=CustomerType.RETAIL.value,
                wallet_balance_irr=50000,
            )
            session.add(self.user)
            await session.commit()
            await session.refresh(self.user)
            self.user_id = self.user.id

        self.token = generate_customer_session_token(self.user_id)
        self.client.cookies.set(CUSTOMER_COOKIE_NAME, self.token)

    async def asyncTearDown(self):
        app.dependency_overrides.clear()
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await self.engine.dispose()

    async def test_update_customer_profile(self):
        payload = {
            "full_name": "آریان فرنیا",
            "phone_number": "09121112233",
            "address": "تهران، میرداماد، پلاک ۱، واحد ۴",
            "postal_code": "1987654321",
        }
        resp = self.client.post("/api/customer/profile", json=payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["customer"]["full_name"], "آریان فرنیا")
        self.assertEqual(data["customer"]["phone_number"], "09121112233")
        self.assertEqual(data["customer"]["address"], "تهران، میرداماد، پلاک ۱، واحد ۴")
        self.assertEqual(data["customer"]["postal_code"], "1987654321")

        # Verify DB
        async with self.session_factory() as session:
            u = await session.get(User, self.user_id)
            self.assertEqual(u.full_name, "آریان فرنیا")
            self.assertEqual(u.address, "تهران، میرداماد، پلاک ۱، واحد ۴")

    async def test_customer_ticket_lifecycle(self):
        # 1. Create ticket
        ticket_payload = {
            "subject": "پیگیری سفارش شماره ۱۰۰",
            "message": "سلام، لطفا کد رهگیری پست را بفرمایید.",
            "priority": "HIGH",
        }
        resp = self.client.post("/api/customer/tickets", json=ticket_payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        ticket_id = data["ticket_id"]
        self.assertGreater(ticket_id, 0)

        # 2. Get ticket details
        resp = self.client.get(f"/api/customer/tickets/{ticket_id}")
        self.assertEqual(resp.status_code, 200)
        t_data = resp.json()
        self.assertTrue(t_data["success"])
        ticket = t_data["ticket"]
        self.assertEqual(ticket["subject"], "پیگیری سفارش شماره ۱۰۰")
        self.assertEqual(ticket["status"], "OPEN")
        self.assertEqual(len(ticket["messages"]), 1)
        self.assertEqual(ticket["messages"][0]["message"], "سلام، لطفا کد رهگیری پست را بفرمایید.")

        # 3. Reply to ticket
        reply_payload = {"message": "ممنون، منتظر پاسخ شما هستم."}
        resp = self.client.post(f"/api/customer/tickets/{ticket_id}/reply", json=reply_payload)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["success"])

        # 4. Check messages again
        resp = self.client.get(f"/api/customer/tickets/{ticket_id}")
        t_data = resp.json()
        self.assertEqual(len(t_data["ticket"]["messages"]), 2)
        self.assertEqual(t_data["ticket"]["messages"][1]["message"], "ممنون، منتظر پاسخ شما هستم.")

    async def test_my_account_page_renders_with_tabs(self):
        resp = self.client.get("/my-account")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(
            ("مشخصات و نشانی من" in resp.text) or ("Profile & Address" in resp.text)
        )
        self.assertTrue(
            ("پشتیبانی و تیکت‌ها" in resp.text) or ("Support & Tickets" in resp.text)
        )
        self.assertIn("tab-pane-profile", resp.text)
        self.assertIn("tab-pane-tickets", resp.text)
