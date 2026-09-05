import asyncio
import uuid
import random
import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from fastapi.testclient import TestClient
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from main import app
from app.database import get_session_context, init_db
from app.models.user import User
from app.models.product import Product
from app.models.order import Order, OrderItem, OrderStatus
from app.models.admin_user import AdminUser, AdminRole
from app.web.auth import hash_password, create_access_token
from app.services.order_followup import (
    format_order_followup_message,
    send_order_followup_to_customer
)


def test_format_order_followup_messages():
    """Verify message formatting and inline keyboards for each lifecycle status"""
    order = MagicMock()
    order.order_number = "ORD-TEST-100"
    order.total_amount_irr = 350000
    order.currency = "IRT"
    order.total_amount_currency = 0.0
    order.shipping_address = "تهران، خیابان ولیعصر، پلاک ۱۰"

    item = MagicMock()
    item.product_title = "غذای خشک سگ رویال کنین"
    item.variation_title = "۲ کیلوگرمی"
    item.quantity = 1
    order.items = [item]

    # 1. APPROVED
    msg_app, kb_app = format_order_followup_message(order, OrderStatus.APPROVED.value)
    assert "سفارش شما تایید شد" in msg_app
    assert "ORD-TEST-100" in msg_app
    assert "350,000" in msg_app
    assert "غذای خشک سگ رویال کنین" in msg_app

    # 2. PROCESSING
    msg_proc, kb_proc = format_order_followup_message(order, OrderStatus.PROCESSING.value)
    assert "در حال پردازش و بسته‌بندی است" in msg_proc
    assert "ORD-TEST-100" in msg_proc

    # 3. SHIPPED - POST
    order.delivery_type = "POST"
    order.tracking_code = "123456789012345678901234"
    order.shipping_note = "ارسال از طریق باجه مرکزی"
    msg_post, kb_post = format_order_followup_message(order, OrderStatus.SHIPPED.value)
    assert "تحویل اداره پست / تیپاکس شد" in msg_post
    assert "123456789012345678901234" in msg_post
    assert "https://tracking.post.ir/?id=123456789012345678901234" in msg_post
    assert kb_post is not None
    assert any("سامانه آنلاین رهگیری پست" in b.text for row in kb_post.inline_keyboard for b in row)

    # 4. SHIPPED - COURIER
    order.delivery_type = "COURIER"
    order.courier_name = "علی اکبری (اسنپ‌باکس)"
    order.courier_phone = "09129876543"
    order.shipping_note = "تحویل تا ساعت ۱۶"
    msg_cour, kb_cour = format_order_followup_message(order, OrderStatus.SHIPPED.value)
    assert "تحویل پیک موتوری شد" in msg_cour
    assert "علی اکبری" in msg_cour
    assert "09129876543" in msg_cour
    assert "تحویل تا ساعت ۱۶" in msg_cour

    # 5. SHIPPED - IN_PERSON
    order.delivery_type = "IN_PERSON"
    order.pickup_address = "تهران، میدان تجریش، فروشگاه پت‌شاپ مرکزی"
    order.pickup_hours = "۱۰ الی ۲۱"
    order.courier_phone = "02122334455"
    order.shipping_note = "مراجعه با کارت شناسایی"
    msg_inp, kb_inp = format_order_followup_message(order, OrderStatus.SHIPPED.value)
    assert "آماده تحویل حضوری است" in msg_inp
    assert "میدان تجریش" in msg_inp
    assert "۱۰ الی ۲۱" in msg_inp
    assert "02122334455" in msg_inp

    # 6. REJECTED
    msg_rej, kb_rej = format_order_followup_message(order, OrderStatus.REJECTED.value, {"reason": "مبلغ واریزی کمتر از فاکتور است"})
    assert "عدم تایید فیش / سفارش" in msg_rej
    assert "مبلغ واریزی کمتر از فاکتور است" in msg_rej


def test_send_order_followup_to_customer_async():
    """Verify send_order_followup_to_customer loads relationship and dispatches message"""
    rand_tg_id = random.randint(100000000, 999999999)
    uid = uuid.uuid4().hex[:6]

    async def _run():
        await init_db()
        async with get_session_context() as session:
            user = User(
                telegram_id=rand_tg_id,
                username=f"cust_{uid}",
                full_name="کاربر تستی"
            )
            session.add(user)
            await session.flush()

            order = Order(
                order_number=f"ORD-NOTIFY-{uid}",
                user_id=user.id,
                total_amount_irr=200000,
                status=OrderStatus.PENDING_APPROVAL.value,
                delivery_type="COURIER",
                courier_phone="09121112233",
                courier_name="پیک تستی"
            )
            session.add(order)
            await session.commit()
            order_id = order.id

        mock_bot = AsyncMock()
        async with get_session_context() as session:
            ok = await send_order_followup_to_customer(
                bot=mock_bot,
                session=session,
                order_id=order_id,
                new_status=OrderStatus.SHIPPED.value
            )

        assert ok is True
        mock_bot.send_message.assert_called_once()
        args, kwargs = mock_bot.send_message.call_args
        assert kwargs["chat_id"] == rand_tg_id
        assert f"ORD-NOTIFY-{uid}" in kwargs["text"]
        assert "09121112233" in kwargs["text"]
        assert kwargs["parse_mode"] == "HTML"

    asyncio.run(_run())


def test_dispatch_tracking_api_rbac():
    """Verify /admin/api/orders/{order_id}/dispatch-tracking authorization & behavior"""
    client = TestClient(app)
    uid = uuid.uuid4().hex[:6]
    rand_tg = random.randint(100000000, 999999999)

    dev_user = f"dev_{uid}"
    mgr_user = f"mgr_{uid}"
    ful_user = f"ful_{uid}"
    act_user = f"act_{uid}"

    async def _setup():
        await init_db()
        async with get_session_context() as session:
            dev = AdminUser(
                username=dev_user,
                password_hash=hash_password("Pass123!"),
                full_name="Developer Dispatcher",
                role=AdminRole.DEVELOPER,
                is_active=True
            )
            store_mgr = AdminUser(
                username=mgr_user,
                password_hash=hash_password("Pass123!"),
                full_name="Store Manager Dispatcher",
                role=AdminRole.STORE_MANAGER,
                is_active=True
            )
            fulfill = AdminUser(
                username=ful_user,
                password_hash=hash_password("Pass123!"),
                full_name="Fulfillment Dispatcher",
                role=AdminRole.FULFILLMENT,
                is_active=True
            )
            acct = AdminUser(
                username=act_user,
                password_hash=hash_password("Pass123!"),
                full_name="Accountant Dispatcher",
                role=AdminRole.ACCOUNTANT,
                is_active=True
            )
            cust = User(
                telegram_id=rand_tg,
                username=f"cust_{uid}",
                full_name="مشتری رهگیری"
            )
            session.add_all([dev, store_mgr, fulfill, acct, cust])
            await session.flush()

            order = Order(
                order_number=f"ORD-DISP-{uid}",
                user_id=cust.id,
                total_amount_irr=450000,
                status=OrderStatus.APPROVED.value,
                delivery_type="POST"
            )
            session.add(order)
            await session.commit()
            return order.id

    order_id = asyncio.run(_setup())

    dev_token = create_access_token(data={"sub": dev_user, "role": AdminRole.DEVELOPER})
    mgr_token = create_access_token(data={"sub": mgr_user, "role": AdminRole.STORE_MANAGER})
    ful_token = create_access_token(data={"sub": ful_user, "role": AdminRole.FULFILLMENT})
    act_token = create_access_token(data={"sub": act_user, "role": AdminRole.ACCOUNTANT})

    # 1. Accountant must be FORBIDDEN (403)
    res_acct = client.post(
        f"/admin/api/orders/{order_id}/dispatch-tracking",
        json={"delivery_type": "POST", "tracking_code": "111222333444"},
        cookies={"store_admin_session": act_token}
    )
    assert res_acct.status_code == 403

    # 2. Fulfillment role must SUCCEED (200)
    with patch("app.web.routes.orders.send_order_followup_to_customer", new_callable=AsyncMock) as mock_follow:
        mock_follow.return_value = True
        res_ful = client.post(
            f"/admin/api/orders/{order_id}/dispatch-tracking",
            json={
                "delivery_type": "COURIER",
                "courier_phone": "09120003344",
                "courier_name": "پیک سریع",
                "shipping_note": "تحویل ۳۰ دقیقه دیگر",
                "new_status": "SHIPPED",
                "notify_customer": True
            },
            cookies={"store_admin_session": ful_token}
        )
        assert res_ful.status_code == 200
        data = res_ful.json()
        assert data["success"] is True
        assert data["status"] == "SHIPPED"
        assert data["courier_phone"] == "09120003344"
        mock_follow.assert_called_once()

    # 3. Store Manager role must SUCCEED (200)
    with patch("app.web.routes.orders.send_order_followup_to_customer", new_callable=AsyncMock) as mock_follow:
        mock_follow.return_value = True
        res_mgr = client.post(
            f"/admin/api/orders/{order_id}/dispatch-tracking",
            json={
                "delivery_type": "IN_PERSON",
                "pickup_address": "فروشگاه مرکزی خیابان آزادی",
                "pickup_hours": "۹ الی ۱۸",
                "courier_phone": "02166554433",
                "new_status": "PROCESSING",
                "notify_customer": True
            },
            cookies={"store_admin_session": mgr_token}
        )
        assert res_mgr.status_code == 200
        data = res_mgr.json()
        assert data["success"] is True
        assert data["status"] == "PROCESSING"
        assert data["delivery_type"] == "IN_PERSON"

    # 4. Developer role must SUCCEED (200)
    with patch("app.web.routes.orders.send_order_followup_to_customer", new_callable=AsyncMock) as mock_follow:
        mock_follow.return_value = True
        res_dev = client.post(
            f"/admin/api/orders/{order_id}/dispatch-tracking",
            json={
                "delivery_type": "POST",
                "tracking_code": "987654321098765432109876",
                "new_status": "SHIPPED",
                "notify_customer": True
            },
            cookies={"store_admin_session": dev_token}
        )
        assert res_dev.status_code == 200
        data = res_dev.json()
        assert data["success"] is True
        assert data["status"] == "SHIPPED"
        assert data["tracking_code"] == "987654321098765432109876"
