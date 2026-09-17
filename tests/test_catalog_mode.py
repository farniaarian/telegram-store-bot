import asyncio
import unittest
import re
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient
from sqlalchemy.future import select

from main import app
from app.config import settings
from app.database import init_db, get_session_context
from app.models.product import Product
from app.models.order import Order, OrderStatus
from app.models.ticket import Ticket, TicketMessage
from app.bot.keyboards.inline import get_products_keyboard, get_product_detail_keyboard


class TestCatalogMode(unittest.TestCase):
    def test_catalog_model_and_enum(self):
        async def _run():
            await init_db()
            assert hasattr(Product, "is_catalog")
            assert OrderStatus.INQUIRY == "INQUIRY"
            assert OrderStatus.INQUIRY.fa_title == "📩 استعلام قیمت (کاتالوگ)"

            async with get_session_context() as session:
                prod = Product(
                    title="کالای کاتالوگ تست ۱",
                    base_price_usd=0.0,
                    stock_quantity=10,
                    is_active=True,
                    is_catalog=True,
                )
                session.add(prod)
                await session.commit()
                await session.refresh(prod)
                assert prod.is_catalog is True
                assert prod.id is not None

        asyncio.run(_run())

    def test_admin_catalog_crud_and_bulk(self):
        with TestClient(app) as client:
            # 1. Login
            login_res = client.post(
                "/admin/login",
                data={
                    "username": settings.WEB_ADMIN_USERNAME,
                    "password": settings.WEB_ADMIN_PASSWORD,
                },
                follow_redirects=False,
            )
            assert login_res.status_code == 302

            # 2. Add product with is_catalog=true
            add_res = client.post(
                "/admin/products/add",
                data={
                    "title": "محصول کاتالوگی آزمایشی",
                    "brand": "برند لوکس",
                    "product_type": "simple",
                    "base_price_usd": 0,
                    "stock_quantity": 5,
                    "low_stock_threshold": 1,
                    "description": "توضیحات کالای آزمایشی کاتالوگ",
                    "is_catalog": "true",
                },
                follow_redirects=False,
            )
            assert add_res.status_code == 302

            # 3. Find created product
            list_res = client.get("/admin/products")
            assert list_res.status_code == 200
            assert "محصول کاتالوگی آزمایشی" in list_res.text
            assert "کاتالوگ (استعلام)" in list_res.text

            matches = re.findall(r"openEditProductModal\((\d+)\)", list_res.text)
            assert len(matches) > 0
            prod_id = int(matches[0])

            # 4. Check data endpoint
            data_res = client.get(f"/admin/products/{prod_id}/data")
            assert data_res.status_code == 200
            data = data_res.json()
            assert data["is_catalog"] is True

            # 5. Bulk action: disable catalog
            bulk_res1 = client.post(
                "/admin/products/bulk-action",
                json={
                    "action": "set_catalog",
                    "product_ids": [prod_id],
                    "is_catalog": False,
                },
            )
            assert bulk_res1.status_code == 200
            assert bulk_res1.json()["success"] is True

            data_res2 = client.get(f"/admin/products/{prod_id}/data")
            assert data_res2.json()["is_catalog"] is False

            # 6. Bulk action: re-enable catalog
            bulk_res2 = client.post(
                "/admin/products/bulk-action",
                json={
                    "action": "set_catalog",
                    "product_ids": [prod_id],
                    "is_catalog": True,
                },
            )
            assert bulk_res2.status_code == 200
            assert bulk_res2.json()["success"] is True
            data_res3 = client.get(f"/admin/products/{prod_id}/data")
            assert data_res3.json()["is_catalog"] is True

    def test_webapp_inquiry_flow_and_admin_quote(self):
        async def _run():
            await init_db()
            async with get_session_context() as session:
                # Create a catalog product
                cat_prod = Product(
                    title="محصول خاص استعلامی مینی‌اپ",
                    base_price_usd=0,
                    stock_quantity=1,
                    is_active=True,
                    is_catalog=True,
                )
                session.add(cat_prod)
                await session.commit()
                await session.refresh(cat_prod)
                cat_prod_id = cat_prod.id

            with TestClient(app) as client:
                # 1. WebApp bootstrap returns is_catalog
                boot_res = client.get("/api/webapp/bootstrap?telegram_id=999888777")
                assert boot_res.status_code == 200
                boot_data = boot_res.json()
                found = any(
                    p["id"] == cat_prod_id and p.get("is_catalog") is True
                    for p in boot_data["products"]
                )
                assert found is True

                # 2. Submit Inquiry
                with patch(
                    "app.services.reporting.send_new_order_alert",
                    new_callable=AsyncMock,
                ):
                    inquiry_res = client.post(
                        "/api/webapp/inquiry",
                        json={
                            "telegram_id": 999888777,
                            "username": "test_buyer",
                            "customer_name": "خریدار تستی",
                            "phone": "09129998877",
                            "product_id": cat_prod_id,
                            "quantity": 1,
                            "notes": "لطفاً قیمت رنگ مشکی را بفرمایید",
                        },
                    )
                    assert inquiry_res.status_code == 200
                    inq_data = inquiry_res.json()
                    assert inq_data["status"] == "success"
                    assert "order_id" in inq_data
                    assert "ticket_id" in inq_data
                    order_id = inq_data["order_id"]
                    ticket_id = inq_data["ticket_id"]

                # 3. Verify in database
                async with get_session_context() as session:
                    order = await session.get(Order, order_id)
                    assert order is not None
                    assert order.status == OrderStatus.INQUIRY.value
                    assert order.total_amount_irr == 0

                    ticket = await session.get(Ticket, ticket_id)
                    assert ticket is not None
                    assert "استعلام قیمت" in ticket.subject

                    msg_res = await session.execute(
                        select(TicketMessage).where(
                            TicketMessage.ticket_id == ticket_id
                        )
                    )
                    msgs = msg_res.scalars().all()
                    assert len(msgs) >= 1
                    assert "محصول خاص استعلامی مینی‌اپ" in msgs[0].message

                # 4. Admin quotes price and changes status to PENDING_PAYMENT
                login_res = client.post(
                    "/admin/login",
                    data={
                        "username": settings.WEB_ADMIN_USERNAME,
                        "password": settings.WEB_ADMIN_PASSWORD,
                    },
                    follow_redirects=False,
                )
                assert login_res.status_code == 302

                edit_res = client.post(
                    f"/admin/api/orders/{order_id}/edit",
                    json={
                        "status": "PENDING_PAYMENT",
                        "total_amount_irr": 15000000,
                        "admin_notes": "قیمت ۱۵ میلیون تومان پیشنهاد شد.",
                    },
                )
                assert edit_res.status_code == 200
                assert edit_res.json()["status"] == "PENDING_PAYMENT"

                # Check order updated
                async with get_session_context() as session:
                    updated_order = await session.get(Order, order_id)
                    assert updated_order.status == "PENDING_PAYMENT"
                    assert updated_order.total_amount_irr == 15000000

        asyncio.run(_run())

    def test_bot_keyboards_catalog_mode(self):
        async def _run():
            await init_db()
            async with get_session_context() as session:
                simple_cat = Product(
                    title="کاتالوگ ساده",
                    base_price_usd=0,
                    stock_quantity=10,
                    is_active=True,
                    is_catalog=True,
                )
                session.add(simple_cat)
                await session.commit()
                await session.refresh(simple_cat)

                # Products list keyboard
                kb_list = get_products_keyboard([simple_cat], page=1)
                found_inquiry_btn = False
                for row in kb_list.inline_keyboard:
                    for btn in row:
                        if "استعلام" in btn.text or "Inquiry" in btn.text:
                            found_inquiry_btn = True
                assert found_inquiry_btn is True

                # Product detail keyboard
                kb_detail = get_product_detail_keyboard(simple_cat)
                found_detail_inquiry_btn = False
                for row in kb_detail.inline_keyboard:
                    for btn in row:
                        if btn.callback_data == f"inquire_prod:{simple_cat.id}":
                            found_detail_inquiry_btn = True
                            assert "استعلام" in btn.text or "Inquiry" in btn.text
                assert found_detail_inquiry_btn is True

        asyncio.run(_run())

    def test_bot_inquiry_callback_handler(self):
        from unittest.mock import MagicMock
        from app.bot.handlers.catalog import cb_handle_catalog_inquiry
        from app.bot.handlers.cart import cb_cart_add

        async def _run():
            await init_db()
            async with get_session_context() as session:
                cat_prod = Product(
                    title="دوربین عکاسی پیشرفته",
                    base_price_usd=0,
                    stock_quantity=3,
                    is_active=True,
                    is_catalog=True,
                )
                session.add(cat_prod)
                await session.commit()
                await session.refresh(cat_prod)
                p_id = cat_prod.id

            # 1. Test cb_handle_catalog_inquiry
            query = MagicMock()
            query.data = f"inquire_prod:{p_id}"
            query.from_user.id = 55443322
            query.from_user.username = "testuser"
            query.from_user.first_name = "تستر"
            query.from_user.full_name = "کاربر تستر"
            query.answer = AsyncMock()
            query.message = MagicMock()
            query.message.answer = AsyncMock()

            with patch(
                "app.services.reporting.send_new_order_alert", new_callable=AsyncMock
            ):
                await cb_handle_catalog_inquiry(query)

            query.answer.assert_called_once()
            query.message.answer.assert_called_once()
            ans_text = query.message.answer.call_args[0][0]
            assert "استعلام قیمت" in ans_text
            assert "دوربین عکاسی پیشرفته" in ans_text

            # Verify in DB
            async with get_session_context() as session:
                res = await session.execute(
                    select(Order).where(Order.status == OrderStatus.INQUIRY.value)
                )
                orders = res.scalars().all()
                assert any(
                    o.customer_notes and "دوربین عکاسی پیشرفته" in o.customer_notes
                    for o in orders
                )

            # 2. Test cb_cart_add guard for catalog product
            cart_query = MagicMock()
            cart_query.data = f"cart_add:{p_id}"
            cart_query.from_user.id = 55443322
            cart_query.answer = AsyncMock()

            state = AsyncMock()
            await cb_cart_add(cart_query, state)
            cart_query.answer.assert_called_once()
            alert_text = cart_query.answer.call_args[0][0]
            assert "کاتالوگ" in alert_text

        asyncio.run(_run())
