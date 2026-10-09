import unittest
import hmac
import hashlib
import time
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from fastapi.testclient import TestClient

from app.database import Base, get_db
from app.models.user import User, CustomerType
from app.config import settings
from app.web.routes.customer_auth import set_bot_login_token, CUSTOMER_COOKIE_NAME
from main import app


class TestTelegramStorefrontLogin(unittest.IsolatedAsyncioTestCase):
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

    async def asyncTearDown(self):
        app.dependency_overrides.clear()
        await self.engine.dispose()

    async def test_telegram_login_page_renders(self):
        resp = self.client.get("/auth/login")
        self.assertEqual(resp.status_code, 200)
        html = resp.text
        self.assertIn("btn-open-telegram", html)
        self.assertTrue("ورود" in html or "Sign In" in html or "Login" in html or "Sign in" in html)

    async def test_request_and_check_bot_login_lifecycle(self):
        settings.TELEGRAM_BOT_USERNAME = "test_store_bot"
        # 1. Request bot login token
        req_resp = self.client.post("/api/auth/telegram/request-bot-login", json={})
        self.assertEqual(req_resp.status_code, 200)
        data = req_resp.json()
        self.assertTrue(data["success"])
        token = data["token"]
        self.assertTrue(token)
        self.assertIn("start=login_", data["deep_link"])

        # 2. Check token - should be pending initially
        check1 = self.client.get(f"/api/auth/telegram/check-bot-login?token={token}")
        self.assertEqual(check1.status_code, 200)
        self.assertEqual(check1.json()["status"], "pending")

        # 3. Simulate bot confirmation in database & cache
        async with self.session_factory() as session:
            test_user = User(
                telegram_id=999888777,
                username="test_customer",
                full_name="علی تستی",
                customer_type=CustomerType.RETAIL.value,
                preferred_currency="IRT",
            )
            session.add(test_user)
            await session.commit()
            await session.refresh(test_user)
            user_id = test_user.id

        await set_bot_login_token(
            token,
            {
                "status": "confirmed",
                "user_id": user_id,
                "telegram_id": 999888777,
                "confirmed_at": time.time(),
            },
        )

        # 4. Check token again - should be confirmed and return session cookie
        check2 = self.client.get(f"/api/auth/telegram/check-bot-login?token={token}")
        self.assertEqual(check2.status_code, 200)
        res2 = check2.json()
        self.assertEqual(res2["status"], "confirmed")
        self.assertTrue(res2["success"])
        self.assertIn(CUSTOMER_COOKIE_NAME, check2.cookies)

    async def test_webapp_instant_login(self):
        bot_token = settings.BOT_TOKEN or "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz"
        settings.BOT_TOKEN = bot_token

        # Build valid Telegram WebApp initData string
        auth_date = int(time.time())
        user_json = '{"id":777666555,"first_name":"سارا","last_name":"احمدی","username":"sara_a"}'
        params = {
            "auth_date": str(auth_date),
            "query_id": "AAHdF6IQAAAAAN0XohD_test",
            "user": user_json,
        }
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
        secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
        hash_val = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

        init_data = f"auth_date={auth_date}&hash={hash_val}&query_id=AAHdF6IQAAAAAN0XohD_test&user={user_json}"

        resp = self.client.post(
            "/api/auth/telegram/webapp-login",
            json={"init_data": init_data, "next": "/my-account"},
        )
        self.assertEqual(resp.status_code, 200)
        res_data = resp.json()
        self.assertTrue(res_data["success"])
        self.assertIn(CUSTOMER_COOKIE_NAME, resp.cookies)
