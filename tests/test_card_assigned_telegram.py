import unittest
from unittest.mock import AsyncMock, patch, MagicMock
from fastapi.testclient import TestClient
from sqlalchemy.future import select
from sqlalchemy import delete

from main import app
from app.config import settings
from app.database import init_db, get_session_context
from app.models.card import BankCard
from app.models.order import Order, OrderStatus
from app.models.user import User
from app.services.reporting import send_receipt_for_approval


class TestCardAssignedTelegram(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await init_db()
        async with get_session_context() as session:
            # Clean up previous test cards
            await session.execute(
                delete(BankCard).where(
                    BankCard.card_number.in_(["6037998811223344", "6037998855667788"])
                )
            )
            await session.commit()

            # Create a card with assigned telegram username
            card = BankCard(
                gateway_type="IRANIAN_CARD",
                currency="IRT",
                bank_name="بانک سامان تست",
                cardholder_name="سارا حسینی",
                card_number="6037998811223344",
                assigned_telegram_user="@sarah_accountant",
                is_active=True,
                usage_count=0,
            )
            session.add(card)
            await session.commit()
            self.test_card_id = card.id

    async def asyncTearDown(self):
        async with get_session_context() as session:
            await session.execute(
                delete(Order).where(Order.tracking_code.like("TG-TAG-%"))
            )
            await session.execute(
                delete(BankCard).where(
                    BankCard.card_number.in_(["6037998811223344", "6037998855667788"])
                )
            )
            await session.execute(delete(User).where(User.telegram_id == 999888777))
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

    def test_telegram_mention_tag_formatting(self):
        """Test telegram_mention_tag property across username, plain text, numeric ID, and None."""
        c1 = BankCard(
            card_number="1111",
            cardholder_name="A",
            bank_name="B",
            assigned_telegram_user="@john_doe",
        )
        self.assertEqual(c1.telegram_mention_tag, "@john_doe")

        c2 = BankCard(
            card_number="2222",
            cardholder_name="A",
            bank_name="B",
            assigned_telegram_user="john_doe",
        )
        self.assertEqual(c2.telegram_mention_tag, "@john_doe")

        c3 = BankCard(
            card_number="3333",
            cardholder_name="A",
            bank_name="B",
            assigned_telegram_user="987654321",
        )
        self.assertIn("tg://user?id=987654321", c3.telegram_mention_tag)
        self.assertIn("987654321", c3.telegram_mention_tag)

        c4 = BankCard(
            card_number="4444",
            cardholder_name="A",
            bank_name="B",
            assigned_telegram_user=None,
        )
        self.assertEqual(c4.telegram_mention_tag, "")

    def test_add_card_with_assigned_telegram(self):
        """Admin can add a new card with assigned Telegram username via POST /admin/cards/add."""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)
            res = client.post(
                "/admin/cards/add",
                data={
                    "gateway_type": "IRANIAN_CARD",
                    "currency": "IRT",
                    "bank_name": "بانک ملت تست",
                    "cardholder_name": "رضا صادقی",
                    "card_number": "6037-9988-5566-7788",
                    "assigned_telegram_user": "reza_support",
                    "iban": "IR990120000000000000000001",
                    "instructions": "لطفاً پس از واریز فیش ارسال کنید",
                },
                cookies={"store_admin_session": cookie},
                follow_redirects=False,
            )
            self.assertEqual(res.status_code, 302)

            # Check DB
            import asyncio

            async def _check():
                async with get_session_context() as session:
                    res_c = await session.execute(
                        select(BankCard).where(
                            BankCard.card_number == "6037998855667788"
                        )
                    )
                    return res_c.scalar_one_or_none()

            saved = asyncio.run(_check())
            self.assertIsNotNone(saved)
            self.assertEqual(saved.assigned_telegram_user, "@reza_support")

    def test_edit_card_assigned_telegram(self):
        """Admin can edit an existing card to update its assigned Telegram user."""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)
            res = client.post(
                f"/admin/cards/{self.test_card_id}/edit",
                data={
                    "gateway_type": "IRANIAN_CARD",
                    "currency": "IRT",
                    "bank_name": "بانک سامان تست ویرایش شده",
                    "cardholder_name": "سارا حسینی",
                    "card_number": "6037998811223344",
                    "assigned_telegram_user": "123456789",  # Numeric Telegram ID
                    "is_active": "true",
                },
                cookies={"store_admin_session": cookie},
                follow_redirects=False,
            )
            self.assertEqual(res.status_code, 302)

            # Verify in DB
            import asyncio

            async def _check():
                async with get_session_context() as session:
                    c = await session.get(BankCard, self.test_card_id)
                    return c.assigned_telegram_user, c.bank_name

            tg_user, b_name = asyncio.run(_check())
            self.assertEqual(tg_user, "123456789")
            self.assertEqual(b_name, "بانک سامان تست ویرایش شده")

    def test_cards_page_renders_assigned_telegram_and_edit_modal(self):
        """Cards list page displays assigned Telegram username and edit button."""
        with TestClient(app) as client:
            cookie = self._get_admin_cookie(client)
            res = client.get("/admin/cards", cookies={"store_admin_session": cookie})
            self.assertEqual(res.status_code, 200)
            self.assertIn("مسئول تلگرام", res.text)
            self.assertIn("@sarah_accountant", res.text)
            self.assertIn("openEditCardModal(this)", res.text)
            self.assertIn('id="edit-card-modal"', res.text)

    def test_send_receipt_for_approval_tags_card_admin(self):
        """When sending a payment receipt for approval, the caption tags the card's assigned Telegram user."""
        import asyncio

        async def _test_flow():
            async with get_session_context() as session:
                # Create test user and order
                u = User(
                    telegram_id=999888777,
                    username="receipt_buyer",
                    full_name="خریدار فیش",
                )
                session.add(u)
                await session.flush()

                order = Order(
                    user_id=u.id,
                    order_number="ORD-RCPT-TAG1",
                    bank_card_id=self.test_card_id,
                    status=OrderStatus.PENDING_APPROVAL.value,
                    items_total_irr=500000,
                    total_amount_irr=500000,
                    receipt_image_url="receipts/fake_receipt.jpg",
                    receipt_telegram_file_id="AgACAgIAAxkBAAI...",
                    tracking_code="TG-TAG-001",
                )
                session.add(order)
                await session.commit()
                order_id = order.id

            mock_bot = AsyncMock()
            mock_sent = MagicMock()
            mock_sent.message_id = 9999
            mock_bot.send_photo.return_value = mock_sent

            with patch(
                "app.services.reporting.get_supergroup_config",
                return_value={"supergroup_id": -100123456789, "topic_receipts_id": 42},
            ):
                async with get_session_context() as session:
                    await send_receipt_for_approval(mock_bot, session, order_id)

            mock_bot.send_photo.assert_called_once()
            call_kwargs = mock_bot.send_photo.call_args.kwargs
            caption = call_kwargs["caption"]
            # Verify the assigned telegram user is mentioned
            self.assertIn("@sarah_accountant", caption)
            self.assertIn("مسئول کارت", caption)
            self.assertIn(
                "لطفاً فیش و واریزی به این کارت را هرچه سریع‌تر بررسی فرمایید", caption
            )

        asyncio.run(_test_flow())
