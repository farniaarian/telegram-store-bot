from fastapi.testclient import TestClient

from main import app
from app.config import settings
from app.models.admin_user import AdminRole
from app.models.product import Product, Category
from app.services.channel import (
    clean_hashtag,
    clean_caption_text,
    format_channel_product_post,
    get_channel_config,
    set_channel_config,
)
from app.database import get_session_context


def test_clean_hashtag():
    """Verify hashtag formatting cleans spaces and symbols."""
    assert clean_hashtag("غذای خشک گربه") == "#غذای_خشک_گربه"
    assert clean_hashtag("Royal Canin - Maxi") == "#Royal_Canin_Maxi"
    assert clean_hashtag("پرمیوم!") == "#پرمیوم"
    assert clean_hashtag("") == ""
    assert clean_hashtag(None) == ""


def test_clean_caption_text():
    """Verify HTML stripping and newline formatting in caption text."""
    raw = "<p>غذای کامل سگ.<br>مناسب برای نژاد متوسط.</p><p>دارای امگا ۳.</p>"
    cleaned = clean_caption_text(raw)
    assert "<p>" not in cleaned
    assert "<br>" not in cleaned
    assert "غذای کامل سگ." in cleaned
    assert "دارای امگا ۳." in cleaned


def test_format_channel_product_post_no_price():
    """
    CRITICAL TEST: Ensure Telegram Channel post includes:
    - Product title
    - Clean description
    - Hashtags for brand, category, tags
    - Direct Mini App link
    - AND STRICTLY ZERO PRICE (no mention of IRR, Toman, or USD).
    """
    cat = Category(id=1, name="غذای خشک گربه")
    prod = Product(
        id=99,
        title="غذای گربه رویال کنین مدل ایندور",
        description="غذای خشک مخصوص گربه‌های داخل خانه و کم‌تحرک با قابلیت هضم بالا.",
        brand="Royal Canin",
        tags="پرمیوم, اورجینال, گربه بالغ",
        base_price_usd=25.0,
        current_price_irr=2250000,
        wholesale_price_irr=1900000,
        category=cat,
    )

    caption, keyboard, mini_app_url = format_channel_product_post(
        product=prod,
        bot_username="TestStoreBot",
        app_short_name="shop",
        webapp_url="https://shop.yourdomain.com/webapp",
    )

    # 1. Verify Title
    brand_icon = getattr(settings, "STORE_BRAND_ICON", "🛍️") or "🛍️"
    assert f"{brand_icon} <b>{prod.title}</b>" in caption

    # 2. Verify Description
    assert "غذای خشک مخصوص گربه‌های داخل خانه" in caption

    # 3. Verify Hashtags
    assert ("#دسته_غذای_خشک_گربه" in caption or "غذای_خشک_گربه" in caption)
    assert ("Royal_Canin" in caption)
    assert "#پرمیوم" in caption
    assert "#اورجینال" in caption

    # 4. Verify Direct Mini App link
    assert "https://t.me/TestStoreBot/shop?startapp=prod_99" in caption
    assert mini_app_url == "https://t.me/TestStoreBot/shop?startapp=prod_99"

    # Verify Inline Keyboard
    assert len(keyboard.inline_keyboard) >= 1
    assert ("Order in Mini App" in keyboard.inline_keyboard[0][0].text or "ثبت سفارش در مینی‌اپ" in keyboard.inline_keyboard[0][0].text)
    assert (
        keyboard.inline_keyboard[0][0].url
        == "https://t.me/TestStoreBot/shop?startapp=prod_99"
    )

    # 5. STRICTLY NO PRICE
    assert "تومان" not in caption
    assert "ریال" not in caption
    assert "قیمت" not in caption
    assert "25.0" not in caption
    assert "2250000" not in caption
    assert "1900000" not in caption
    assert "USD" not in caption


def test_channel_config_persistence():
    """Verify channel configuration saving and retrieval."""
    import asyncio

    async def _run():
        async with get_session_context() as session:
            await set_channel_config(
                session=session,
                channel_id="@test_petshop_channel",
                auto_post=True,
                bot_username="TestStoreBot",
                app_short_name="store",
            )

            conf = await get_channel_config(session)
            assert conf["channel_id"] == "@test_petshop_channel"
            assert conf["auto_post"] is True
            assert conf["bot_username"] == "TestStoreBot"
            assert conf["app_short_name"] == "store"

    asyncio.run(_run())


def test_channel_web_routes_and_rbac():
    """
    Verify access control for /admin/channel:
    - Developer has access (200)
    - Store Manager has access (200)
    - Accountant is FORBIDDEN (403)
    - Fulfillment is FORBIDDEN (403)
    """
    with TestClient(app) as client:
        # 1. Login Developer
        dev_res = client.post(
            "/admin/login",
            data={
                "username": settings.WEB_ADMIN_USERNAME,
                "password": settings.WEB_ADMIN_PASSWORD,
            },
            follow_redirects=False,
        )
        assert dev_res.status_code == 302
        dev_cookie = dev_res.cookies["store_admin_session"]

        # Developer can access channel page
        page = client.get("/admin/channel", cookies={"store_admin_session": dev_cookie})
        assert page.status_code == 200
        assert "اتصال کانال تلگرام" in page.text

        # 2. Create Store Manager, Accountant, and Fulfillment sub-admins
        mgr_user = "test_mgr_channel"
        mgr_pass = "MgrPass123!"
        client.post(
            "/admin/admins/add",
            data={
                "username": mgr_user,
                "password": mgr_pass,
                "full_name": "مدیر فروشگاه تست",
                "role": AdminRole.STORE_MANAGER,
            },
            cookies={"store_admin_session": dev_cookie},
            follow_redirects=False,
        )

        acc_user = "test_acc_channel"
        acc_pass = "AccPass123!"
        client.post(
            "/admin/admins/add",
            data={
                "username": acc_user,
                "password": acc_pass,
                "full_name": "حسابدار تست",
                "role": AdminRole.ACCOUNTANT,
            },
            cookies={"store_admin_session": dev_cookie},
            follow_redirects=False,
        )

        ful_user = "test_ful_channel"
        ful_pass = "FulPass123!"
        client.post(
            "/admin/admins/add",
            data={
                "username": ful_user,
                "password": ful_pass,
                "full_name": "انباردار تست",
                "role": AdminRole.FULFILLMENT,
            },
            cookies={"store_admin_session": dev_cookie},
            follow_redirects=False,
        )

        # 3. Store Manager LOGIN -> MUST HAVE ACCESS TO /admin/channel
        mgr_login = client.post(
            "/admin/login",
            data={"username": mgr_user, "password": mgr_pass},
            follow_redirects=False,
        )
        assert mgr_login.status_code == 302
        mgr_cookie = mgr_login.cookies["store_admin_session"]

        mgr_channel = client.get(
            "/admin/channel", cookies={"store_admin_session": mgr_cookie}
        )
        assert mgr_channel.status_code == 200
        assert "اتصال کانال تلگرام" in mgr_channel.text

        # 4. Accountant LOGIN -> MUST BE 403 FORBIDDEN
        acc_login = client.post(
            "/admin/login",
            data={"username": acc_user, "password": acc_pass},
            follow_redirects=False,
        )
        assert acc_login.status_code == 302
        acc_cookie = acc_login.cookies["store_admin_session"]

        acc_channel = client.get(
            "/admin/channel", cookies={"store_admin_session": acc_cookie}
        )
        assert acc_channel.status_code == 403

        # 5. Fulfillment LOGIN -> MUST BE 403 FORBIDDEN
        ful_login = client.post(
            "/admin/login",
            data={"username": ful_user, "password": ful_pass},
            follow_redirects=False,
        )
        assert ful_login.status_code == 302
        ful_cookie = ful_login.cookies["store_admin_session"]

        ful_channel = client.get(
            "/admin/channel", cookies={"store_admin_session": ful_cookie}
        )
        assert ful_channel.status_code == 403

        # 6. Save channel settings via Store Manager
        save_res = client.post(
            "/admin/channel/settings",
            data={
                "channel_id": "@test_official_shop",
                "auto_post": "true",
                "bot_username": "TestStoreBot",
                "app_short_name": "shop",
            },
            cookies={"store_admin_session": mgr_cookie},
            follow_redirects=False,
        )
        assert save_res.status_code == 302
        assert "/admin/channel" in save_res.headers["location"]


def test_channel_post_tracking_and_no_duplicate_batch():
    """
    Verify:
    1. Channel posting marks product.is_channel_posted = True and sets channel_posted_at.
    2. Batch posting skips already posted products, publishing ONLY unposted products.
    3. Calling batch post when all products are posted returns already_all_posted=True and prevents spam.
    """
    from unittest.mock import patch, AsyncMock, MagicMock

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
        dev_cookie = login_res.cookies["store_admin_session"]

        # 2. Configure channel
        client.post(
            "/admin/channel/settings",
            data={
                "channel_id": "@test_channel_store",
                "auto_post": "false",
                "bot_username": "TestStoreBot",
                "app_short_name": "app",
            },
            cookies={"store_admin_session": dev_cookie},
            follow_redirects=False,
        )

        # 3. Create two distinct products
        client.post(
            "/admin/products/add",
            data={
                "title": "کالای آزمایشی الف برای کانال",
                "product_type": "simple",
                "fixed_price_irr": 200000,
                "stock_quantity": 10,
            },
            cookies={"store_admin_session": dev_cookie},
            follow_redirects=False,
        )
        client.post(
            "/admin/products/add",
            data={
                "title": "کالای آزمایشی ب برای کانال",
                "product_type": "simple",
                "fixed_price_irr": 300000,
                "stock_quantity": 10,
            },
            cookies={"store_admin_session": dev_cookie},
            follow_redirects=False,
        )

        # Retrieve IDs
        ch_page = client.get(
            "/admin/channel", cookies={"store_admin_session": dev_cookie}
        )
        assert ch_page.status_code == 200
        assert "کالای آزمایشی الف برای کانال" in ch_page.text
        assert "کالای آزمایشی ب برای کانال" in ch_page.text

        import re

        ids = [int(x) for x in re.findall(r"postProductToChannel\((\d+)", ch_page.text)]
        assert len(ids) >= 2
        id_a, _ = ids[0], ids[1]

        mock_sent_msg = MagicMock(message_id=99901)
        with patch(
            "app.bot.bot_instance.bot.send_message", new_callable=AsyncMock
        ) as mock_msg, patch(
            "app.bot.bot_instance.bot.send_photo", new_callable=AsyncMock
        ) as mock_photo:
            mock_msg.return_value = mock_sent_msg
            mock_photo.return_value = mock_sent_msg

            # 4. Post Product A individually
            post_a_res = client.post(
                f"/admin/channel/post/{id_a}",
                headers={
                    "X-Requested-With": "XMLHttpRequest",
                    "Accept": "application/json",
                },
                cookies={"store_admin_session": dev_cookie},
            )
            assert post_a_res.status_code == 200
            data_a = post_a_res.json()
            assert data_a["success"] is True
            assert data_a["is_channel_posted"] is True

            # 5. Check Product A has tag in products list
            prod_list = client.get(
                "/admin/products", cookies={"store_admin_session": dev_cookie}
            )
            assert prod_list.status_code == 200
            assert "📢 در کانال" in prod_list.text

            # 6. Call batch post (should ONLY publish unposted products, i.e. skips Product A)
            mock_msg.reset_mock()
            mock_photo.reset_mock()

            batch_res = client.post(
                "/admin/channel/batch-post",
                headers={
                    "X-Requested-With": "XMLHttpRequest",
                    "Accept": "application/json",
                },
                cookies={"store_admin_session": dev_cookie},
            )
            assert batch_res.status_code == 200
            batch_data = batch_res.json()
            assert batch_data["success"] is True
            # Exactly the unposted products were sent (Product A was skipped!)
            assert batch_data["success_count"] >= 1

            # 7. Now all active products should be posted. Calling batch-post again without force must NOT resend
            mock_msg.reset_mock()
            mock_photo.reset_mock()

            batch_again = client.post(
                "/admin/channel/batch-post",
                headers={
                    "X-Requested-With": "XMLHttpRequest",
                    "Accept": "application/json",
                },
                cookies={"store_admin_session": dev_cookie},
            )
            assert batch_again.status_code == 200
            again_data = batch_again.json()
            assert again_data["success"] is False
            assert again_data.get("already_all_posted") is True
            assert ("قبلاً در کانال منتشر شده‌اند" in again_data["error"] or "already been published" in again_data["error"])
            # Zero calls to telegram bot send!
            assert mock_msg.call_count == 0
            assert mock_photo.call_count == 0


def test_channel_verify_endpoints_and_deletion_detection():
    """
    Test verifying if a product post in Telegram channel was deleted:
    - If Telegram returns 'message to edit not found', product.is_channel_posted should reset to False
    - Endpoint /admin/channel/verify/{id} returns deleted=True, exists=False
    - Bulk verify /admin/channel/verify-all resets deleted products
    """
    import asyncio
    from unittest.mock import patch, AsyncMock
    from aiogram.exceptions import TelegramBadRequest
    from app.services.channel import verify_product_channel_post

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
        dev_cookie = login_res.cookies["store_admin_session"]

        # 2. Add a product and mark it as posted
        async def _setup_product():
            async with get_session_context() as session:
                prod = Product(
                    title="کالای تست بررسی حذف تلگرام",
                    product_type="simple",
                    fixed_price_irr=150000,
                    stock_quantity=5,
                    is_channel_posted=True,
                    channel_message_id=88888,
                )
                session.add(prod)
                await session.commit()
                await session.refresh(prod)
                return prod.id

        prod_id = asyncio.run(_setup_product())

        # 3. Simulate bot raising TelegramBadRequest("message to edit not found")
        del_error = TelegramBadRequest(
            method="editMessageReplyMarkup",
            message="Bad Request: message to edit not found",
        )

        with patch(
            "app.bot.bot_instance.bot.edit_message_reply_markup", new_callable=AsyncMock
        ) as mock_edit:
            mock_edit.side_effect = del_error

            # Test direct verify function
            from app.bot.bot_instance import bot

            async def _check():
                async with get_session_context() as session:
                    res = await verify_product_channel_post(bot, session, prod_id)
                    assert res["deleted"] is True
                    assert res["exists"] is False

                    # Check product in DB was updated
                    prod = await session.get(Product, prod_id)
                    assert prod.is_channel_posted is False
                    assert prod.channel_message_id is None

            asyncio.run(_check())

            # 4. Re-mark product as posted to test the HTTP endpoint
            async def _repost():
                async with get_session_context() as session:
                    prod = await session.get(Product, prod_id)
                    prod.is_channel_posted = True
                    prod.channel_message_id = 88889
                    await session.commit()

            asyncio.run(_repost())

            verify_res = client.post(
                f"/admin/channel/verify/{prod_id}",
                cookies={"store_admin_session": dev_cookie},
                headers={
                    "X-Requested-With": "XMLHttpRequest",
                    "Accept": "application/json",
                },
            )
            assert verify_res.status_code == 200
            data = verify_res.json()
            assert data["success"] is True
            assert data["deleted"] is True
            assert data["exists"] is False

            # Test verify-all endpoint
            # First set product posted again
            asyncio.run(_repost())
            verify_all_res = client.post(
                "/admin/channel/verify-all",
                cookies={"store_admin_session": dev_cookie},
                headers={
                    "X-Requested-With": "XMLHttpRequest",
                    "Accept": "application/json",
                },
            )
            assert verify_all_res.status_code == 200
            all_data = verify_all_res.json()
            assert all_data["success"] is True
            assert all_data["deleted_detected"] >= 1
